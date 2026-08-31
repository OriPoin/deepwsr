import json

import httpx
import pytest
import respx

from deepwsr.clients.wdapm import WdapmClient
from deepwsr.errors import AppError, ErrorCode

_BASE = "http://wdapm:8080"


def _client() -> WdapmClient:
    return WdapmClient(_BASE, "test-key")


@respx.mock
@pytest.mark.asyncio
async def test_tavily_search_payload_and_mapping() -> None:
    route = respx.post(f"{_BASE}/tavily/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Title",
                        "url": "https://t.example",
                        "raw_content": "raw body",
                        "score": 0.9,
                    }
                ]
            },
        )
    )
    client = _client()

    results = await client.tavily_search("question", max_results=5)

    payload = json.loads(route.calls.last.request.content)
    assert payload == {
        "query": "question",
        "search_depth": "basic",
        "max_results": 5,
        "include_raw_content": False,
    }
    assert route.calls.last.request.headers["Authorization"] == "Bearer test-key"
    assert len(results) == 1
    assert results[0].engine == "wdapm:tavily"
    assert results[0].content == "raw body"
    assert results[0].score == 0.9
    await client.aclose()


@respx.mock
@pytest.mark.asyncio
async def test_exa_search_uses_text_snippet() -> None:
    route = respx.post(f"{_BASE}/exa/search").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"title": "Exa", "url": "https://e.example", "text": "snip"}]},
        )
    )
    client = _client()

    results = await client.exa_search("question", max_results=5)

    payload = json.loads(route.calls.last.request.content)
    assert payload["num_results"] == 5
    assert payload["type"] == "auto"
    assert results[0].engine == "wdapm:exa"
    assert results[0].content == "snip"
    await client.aclose()


@respx.mock
@pytest.mark.asyncio
async def test_timeout_is_retryable() -> None:
    respx.post(f"{_BASE}/tavily/search").mock(side_effect=httpx.ConnectTimeout("timeout"))
    client = _client()

    with pytest.raises(AppError) as excinfo:
        await client.tavily_search("q")

    assert excinfo.value.code is ErrorCode.WDAPM_UNAVAILABLE
    assert excinfo.value.retryable
    await client.aclose()


@respx.mock
@pytest.mark.asyncio
async def test_http_error_is_retryable() -> None:
    respx.post(f"{_BASE}/exa/search").mock(return_value=httpx.Response(500, json={"error": "boom"}))
    client = _client()

    with pytest.raises(AppError) as excinfo:
        await client.exa_search("q")

    assert excinfo.value.code is ErrorCode.WDAPM_UNAVAILABLE
    assert excinfo.value.retryable
    await client.aclose()


@respx.mock
@pytest.mark.asyncio
async def test_missing_results_key_is_invalid_response() -> None:
    respx.post(f"{_BASE}/tavily/search").mock(return_value=httpx.Response(200, json={}))
    client = _client()

    with pytest.raises(AppError) as excinfo:
        await client.tavily_search("q")

    assert excinfo.value.code is ErrorCode.UPSTREAM_INVALID_RESPONSE
    assert excinfo.value.retryable is False
    await client.aclose()


@respx.mock
@pytest.mark.asyncio
async def test_non_list_results_is_invalid_response() -> None:
    respx.post(f"{_BASE}/exa/search").mock(
        return_value=httpx.Response(200, json={"results": {"title": "nope"}})
    )
    client = _client()

    with pytest.raises(AppError) as excinfo:
        await client.exa_search("q")

    assert excinfo.value.code is ErrorCode.UPSTREAM_INVALID_RESPONSE
    await client.aclose()


@respx.mock
@pytest.mark.asyncio
async def test_non_dict_item_is_invalid_response() -> None:
    respx.post(f"{_BASE}/tavily/search").mock(
        return_value=httpx.Response(200, json={"results": ["oops"]})
    )
    client = _client()

    with pytest.raises(AppError) as excinfo:
        await client.tavily_search("q")

    assert excinfo.value.code is ErrorCode.UPSTREAM_INVALID_RESPONSE
    await client.aclose()
