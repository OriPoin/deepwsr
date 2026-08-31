import json

import pytest

from deepwsr.config import Settings
from deepwsr.errors import AppError, ErrorCode
from deepwsr.mcp.tools import handle_instance_info, handle_url_read, handle_web_search
from deepwsr.models import SearchResult
from deepwsr.services.search import SearchService


class FakeDeepSeek:
    async def web_search(self, query: str, **_: object) -> object:
        from deepwsr.clients.deepseek import Citation, WebSearchCall, WebSearchResponse

        return WebSearchResponse(
            query=query,
            answer=f"fast answer: {query}",
            calls=[WebSearchCall(status="completed", queries=["q1"])],
            usage={"input_tokens": 5},
            citations=[Citation(url="https://c.example", title="Cited")],
        )

    async def synthesize(self, query: str, *, context: str, force_search: bool = False) -> object:
        from deepwsr.clients.deepseek import WebSearchResponse

        return WebSearchResponse(query=query, answer=f"deep answer: {query}")

    async def aclose(self) -> None:
        pass


class FakeWdapm:
    async def tavily_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        return [SearchResult(title="t", url="https://t.example", content="c", engine="tavily")]

    async def exa_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        return [SearchResult(title="e", url="https://e.example", content="c", engine="exa")]

    async def aclose(self) -> None:
        pass


class BoomDeepSeek:
    async def web_search(self, query: str, **_: object) -> object:
        raise AppError(ErrorCode.DEEPSEEK_UNAVAILABLE, "upstream down", retryable=True)

    async def synthesize(self, query: str, *, context: str, force_search: bool = False) -> object:
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        pass


class BoomReader:
    async def read(self, url: str) -> object:
        raise AppError(ErrorCode.URL_FETCH_FAILED, "blocked", retryable=True)


def _service(deepseek: object) -> SearchService:
    return SearchService(deepseek, FakeWdapm())  # type: ignore[arg-type]


def _payload(result: object) -> dict[str, object]:
    text = json.loads(result.content[0].text)  # type: ignore[union-attr]
    return text


@pytest.mark.asyncio
async def test_web_search_fast_payload() -> None:
    result = await handle_web_search(_service(FakeDeepSeek()), "question", mode="fast")

    assert result.isError is False
    payload = _payload(result)
    assert payload["mode"] == "fast"
    assert payload["answer"] == "fast answer: question"
    assert payload["search_queries"] == ["q1"]
    assert payload["usage"] == {"input_tokens": 5}
    assert payload["results"] == []
    assert payload["citations"] == [{"url": "https://c.example", "title": "Cited"}]


@pytest.mark.asyncio
async def test_web_search_deep_payload_includes_results() -> None:
    result = await handle_web_search(_service(FakeDeepSeek()), "question", mode="deep")

    payload = _payload(result)
    assert payload["mode"] == "deep"
    assert payload["answer"] == "deep answer: question"
    assert [r["engine"] for r in payload["results"]] == ["tavily", "exa"]


@pytest.mark.asyncio
async def test_web_search_unknown_mode_falls_back_to_fast() -> None:
    result = await handle_web_search(_service(FakeDeepSeek()), "question", mode="bogus")

    payload = _payload(result)
    assert payload["mode"] == "fast"


@pytest.mark.asyncio
async def test_web_search_app_error_is_error_result() -> None:
    result = await handle_web_search(_service(BoomDeepSeek()), "question")

    assert result.isError is True
    payload = _payload(result)
    assert payload["code"] == "deepseek-unavailable"
    assert payload["retryable"] is True


@pytest.mark.asyncio
async def test_url_read_payload() -> None:
    class Reader:
        async def read(self, url: str) -> object:
            from deepwsr.models import ReadResponse

            return ReadResponse(url=url, title="T", markdown="md", status_code=200, used_cdp=True)

    result = await handle_url_read(Reader(), "https://example.com")  # type: ignore[arg-type]

    assert result.isError is False
    payload = _payload(result)
    assert payload["title"] == "T"
    assert payload["markdown"] == "md"
    assert payload["used_cdp"] is True


@pytest.mark.asyncio
async def test_url_read_app_error_is_error_result() -> None:
    result = await handle_url_read(BoomReader(), "https://example.com")  # type: ignore[arg-type]

    assert result.isError is True
    payload = _payload(result)
    assert payload["code"] == "url-fetch-failed"


def test_instance_info_reflects_config() -> None:
    result = handle_instance_info(
        Settings(
            _env_file=None,
            deepseek_api_key="sk",
            wdapm_url="http://w",
            wdapm_api_key="k",
            deepwsr_token="t",
        )  # type: ignore[call-arg]
    )

    payload = _payload(result)
    assert payload["capabilities"] == {
        "web_search": True,
        "deep_search": True,
        "url_read": True,
    }
    assert payload["search_modes"] == ["fast", "deep"]
    assert payload["engines"]["deep"] == ["wdapm:tavily", "wdapm:exa", "deepseek-web-search"]
    assert payload["auth_required"] is True


def test_instance_info_without_credentials() -> None:
    result = handle_instance_info(
        Settings(_env_file=None, deepseek_api_key="", wdapm_url="", wdapm_api_key="")  # type: ignore[call-arg]
    )

    payload = _payload(result)
    assert payload["capabilities"]["web_search"] is False
    assert payload["capabilities"]["deep_search"] is False
    assert payload["auth_required"] is False


def test_instance_info_deep_search_requires_wdapm_api_key() -> None:
    result = handle_instance_info(
        Settings(_env_file=None, deepseek_api_key="sk", wdapm_url="http://w", wdapm_api_key="")  # type: ignore[call-arg]
    )

    payload = _payload(result)
    assert payload["capabilities"]["web_search"] is True
    assert payload["capabilities"]["deep_search"] is False
