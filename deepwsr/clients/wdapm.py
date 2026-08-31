from __future__ import annotations

import logging

import httpx

from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import SearchResult

logger = logging.getLogger(__name__)


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


class WdapmClient:
    """WDAPM metasearch gateway: Tavily + Exa compatible endpoints."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 15.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout
        self._http: httpx.AsyncClient | None = None

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=self._timeout,
                headers={"Authorization": f"Bearer {self._api_key}"},
                trust_env=False,
            )
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def tavily_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        url = f"{self._base_url}/tavily/search"
        client = await self._client()
        try:
            response = await client.post(
                url,
                json={
                    "query": query,
                    "search_depth": "basic",
                    "max_results": max_results,
                    "include_raw_content": False,
                },
            )
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException as exc:
            raise AppError(
                ErrorCode.WDAPM_UNAVAILABLE,
                "WDAPM Tavily search timed out",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                ErrorCode.WDAPM_UNAVAILABLE,
                f"WDAPM Tavily search request failed: {exc}",
                retryable=True,
            ) from exc

        try:
            raw_results = data["results"]
        except (TypeError, KeyError) as exc:
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                f"WDAPM Tavily response missing 'results' field: {exc}",
                retryable=False,
            ) from exc
        if not isinstance(raw_results, list):
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                "WDAPM Tavily response 'results' is not a list",
                retryable=False,
            )

        results: list[SearchResult] = []
        for item in raw_results:
            if not isinstance(item, dict):
                raise AppError(
                    ErrorCode.UPSTREAM_INVALID_RESPONSE,
                    "WDAPM Tavily response item is not an object",
                    retryable=False,
                )
            content = item.get("raw_content")
            if not isinstance(content, str):
                content = item.get("content")
            if not isinstance(content, str):
                content = ""
            score = item.get("score")
            results.append(
                SearchResult(
                    title=_string(item.get("title")),
                    url=_string(item.get("url")),
                    content=content,
                    engine="wdapm:tavily",
                    score=score if isinstance(score, (int, float)) else None,
                )
            )
        return results

    async def exa_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        url = f"{self._base_url}/exa/search"
        client = await self._client()
        try:
            response = await client.post(
                url,
                json={
                    "query": query,
                    "num_results": max_results,
                    "type": "auto",
                    "contents": {"text": True},
                },
            )
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException as exc:
            raise AppError(
                ErrorCode.WDAPM_UNAVAILABLE,
                "WDAPM Exa search timed out",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                ErrorCode.WDAPM_UNAVAILABLE,
                f"WDAPM Exa search request failed: {exc}",
                retryable=True,
            ) from exc

        try:
            raw_results = data["results"]
        except (TypeError, KeyError) as exc:
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                f"WDAPM Exa response missing 'results' field: {exc}",
                retryable=False,
            ) from exc
        if not isinstance(raw_results, list):
            raise AppError(
                ErrorCode.UPSTREAM_INVALID_RESPONSE,
                "WDAPM Exa response 'results' is not a list",
                retryable=False,
            )

        results: list[SearchResult] = []
        for item in raw_results:
            if not isinstance(item, dict):
                raise AppError(
                    ErrorCode.UPSTREAM_INVALID_RESPONSE,
                    "WDAPM Exa response item is not an object",
                    retryable=False,
                )
            snippet = item.get("text")
            if not isinstance(snippet, str):
                snippet = item.get("highlights")
            if not isinstance(snippet, str):
                snippet = ""
            score = item.get("score")
            results.append(
                SearchResult(
                    title=_string(item.get("title")),
                    url=_string(item.get("url")),
                    content=snippet,
                    engine="wdapm:exa",
                    score=score if isinstance(score, (int, float)) else None,
                )
            )
        return results
