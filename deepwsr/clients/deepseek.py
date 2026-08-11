from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from deepwsr.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

SEARCH_TOOL: dict[str, str] = {"type": "web_search"}
TOOL_CHOICE_FORCE: dict[str, str] = {"type": "web_search"}

SYNTHESIS_INSTRUCTIONS = (
    "你是一名搜索整合助手。基于下方提供的搜索结果，用中文回答用户问题。"
    "只在搜索结果范围内作答，不要编造搜索结果之外的信息。"
    "回答中用 [1]、[2] 等编号标注对应来源，并在回答末尾列出来源列表。"
)


@dataclass(frozen=True)
class Citation:
    url: str
    title: str = ""


@dataclass(frozen=True)
class WebSearchCall:
    """A server-side web search invocation.

    OpenAI shape: ``search_uid``. DeepSeek shape: ``action.queries`` (no search_uid).
    """

    status: str
    queries: list[str] = field(default_factory=list)
    search_uid: str = ""


@dataclass(frozen=True)
class WebSearchResponse:
    query: str
    answer: str
    citations: list[Citation] = field(default_factory=list)
    calls: list[WebSearchCall] = field(default_factory=list)
    usage: dict[str, object] = field(default_factory=dict)
    raw: dict[str, object] = field(default_factory=dict)


def parse_response(*, query: str, data: dict[str, object]) -> WebSearchResponse:
    """Parse an OpenAI-compatible Responses API payload into a WebSearchResponse.

    Extracts:
    - output items of type ``message`` -> ``output_text`` blocks -> answer text
    - ``url_citation`` annotations on those blocks -> citations
    - output items of type ``web_search_call`` -> search call status/query list

    Unknown item/block/annotation types are ignored (defensive against
    DeepSeek/OpenAI format drift — the raw payload is always preserved).
    """
    output = data.get("output")
    if not isinstance(output, list):
        raise ValueError("missing 'output' list in Responses API payload")

    answer_parts: list[str] = []
    citations: list[Citation] = []
    calls: list[WebSearchCall] = []

    for item in output:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type == "message":
            content = item.get("content")
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "output_text":
                        continue
                    text = block.get("text")
                    if isinstance(text, str) and text:
                        answer_parts.append(text)
                    for annotation in block.get("annotations") or []:
                        is_citation = (
                            isinstance(annotation, dict)
                            and annotation.get("type") == "url_citation"
                        )
                        if not is_citation:
                            continue
                        url = annotation.get("url")
                        if isinstance(url, str) and url:
                            title = annotation.get("title")
                            citations.append(
                                Citation(url=url, title=title if isinstance(title, str) else "")
                            )
        elif item_type == "web_search_call":
            status = item.get("status")
            search_uid = item.get("search_uid")
            action = item.get("action")
            queries: list[str] = []
            if isinstance(action, dict):
                raw_queries = action.get("queries")
                if isinstance(raw_queries, list):
                    queries = [q for q in raw_queries if isinstance(q, str)]
            calls.append(
                WebSearchCall(
                    status=status if isinstance(status, str) else "",
                    queries=queries,
                    search_uid=search_uid if isinstance(search_uid, str) else "",
                )
            )

    usage = data.get("usage")
    if not isinstance(usage, dict):
        usage = {}

    return WebSearchResponse(
        query=query,
        answer="\n".join(answer_parts),
        citations=citations,
        calls=calls,
        usage=usage,
        raw=data,
    )


class DeepSeekClient:
    """DeepSeek Responses API client: server-side web_search + synthesis."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-v4-flash",
        timeout: float = 60.0,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._http: httpx.AsyncClient | None = None

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=self._timeout,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def web_search(
        self,
        query: str,
        *,
        instructions: str | None = None,
        force_search: bool = True,
    ) -> WebSearchResponse:
        """Run a server-side web search via the Responses API.

        ``force_search=True`` sets ``tool_choice={"type": "web_search"}`` so the
        search always runs; ``force_search=False`` lets the model decide.
        """
        url = f"{self._base_url}/responses"
        payload: dict[str, object] = {
            "model": self._model,
            "input": query,
            "tools": [SEARCH_TOOL],
        }
        if force_search:
            payload["tool_choice"] = TOOL_CHOICE_FORCE
        if instructions:
            payload["instructions"] = instructions

        data = await self._post(url, payload)
        try:
            return parse_response(query=query, data=data)
        except (TypeError, KeyError, ValueError) as exc:
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                f"Unexpected DeepSeek Responses API payload shape: {exc}",
                retryable=False,
                details={"raw": data},
            ) from exc

    async def synthesize(self, query: str, *, context: str) -> str:
        """Synthesize an answer from provided search results (no tools).

        ``context`` is rendered into the instructions (numbered result block).
        """
        url = f"{self._base_url}/responses"
        payload: dict[str, object] = {
            "model": self._model,
            "input": query,
            "instructions": f"{SYNTHESIS_INSTRUCTIONS}\n\n搜索结果：\n{context}",
        }
        data = await self._post(url, payload)
        try:
            return parse_response(query=query, data=data).answer
        except (TypeError, KeyError, ValueError) as exc:
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                f"Unexpected DeepSeek Responses API payload shape: {exc}",
                retryable=False,
                details={"raw": data},
            ) from exc

    async def web_search_stream(
        self,
        query: str,
        *,
        instructions: str | None = None,
        force_search: bool = True,
    ) -> AsyncIterator[tuple[str, dict[str, object]]]:
        """Stream a web_search Responses call, yielding (event_type, event_data).

        SSE format: ``event: <type>`` header + ``data: {json}``; terminal event
        ``response.completed`` carries the full response under ``data.response``.
        """
        url = f"{self._base_url}/responses"
        payload: dict[str, object] = {
            "model": self._model,
            "input": query,
            "tools": [SEARCH_TOOL],
            "stream": True,
        }
        if force_search:
            payload["tool_choice"] = TOOL_CHOICE_FORCE
        if instructions:
            payload["instructions"] = instructions

        client = await self._client()
        try:
            async with client.stream("POST", url, json=payload) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise self._error_from_response(
                        httpx.Response(
                            status_code=response.status_code,
                            request=response.request,
                            content=body,
                        )
                    )
                sse_event = ""
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if line.startswith("event:"):
                        sse_event = line[6:].strip()
                        continue
                    stripped = line[6:] if line.startswith("data:") else line
                    try:
                        data = json.loads(stripped)
                    except ValueError:
                        continue
                    if not isinstance(data, dict):
                        continue
                    type_field = data.get("type")
                    event = sse_event or (type_field if isinstance(type_field, str) else "")
                    sse_event = ""
                    yield (event, data)
        except httpx.TimeoutException as exc:
            raise AppError(
                ErrorCode.DEEPSEEK_UNAVAILABLE,
                f"DeepSeek Responses API timed out after {self._timeout}s",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                ErrorCode.DEEPSEEK_UNAVAILABLE,
                f"DeepSeek Responses API request failed: {exc}",
                retryable=True,
            ) from exc

    async def _post(self, url: str, payload: dict[str, object]) -> dict[str, object]:
        client = await self._client()
        try:
            response = await client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            raise AppError(
                ErrorCode.DEEPSEEK_UNAVAILABLE,
                f"DeepSeek Responses API timed out after {self._timeout}s",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                ErrorCode.DEEPSEEK_UNAVAILABLE,
                f"DeepSeek Responses API request failed: {exc}",
                retryable=True,
            ) from exc

        if response.status_code >= 400:
            raise self._error_from_response(response)

        try:
            data = response.json()
        except ValueError as exc:
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                (f"DeepSeek Responses API returned non-JSON body (HTTP {response.status_code})"),
                retryable=False,
            ) from exc
        if not isinstance(data, dict):
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                "DeepSeek Responses API returned a non-object JSON body",
                retryable=False,
            )
        return data

    def _error_from_response(self, response: httpx.Response) -> AppError:
        try:
            body = response.json()
        except ValueError:
            body = {"error": {"message": response.text[:500]}}
        err = body.get("error") if isinstance(body.get("error"), dict) else {}
        message = err.get("message") or body.get("message") or f"HTTP {response.status_code}"
        retryable = response.status_code in (408, 429) or response.status_code >= 500
        return AppError(
            ErrorCode.DEEPSEEK_UNAVAILABLE,
            str(message),
            retryable=retryable,
            details={
                "status_code": response.status_code,
                "upstream_code": err.get("code") if isinstance(err, dict) else None,
            },
        )
