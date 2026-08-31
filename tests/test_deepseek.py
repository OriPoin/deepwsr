import json

import httpx
import pytest
import respx

from deepwsr.clients.deepseek import (
    Citation,
    DeepSeekClient,
    WebSearchCall,
    parse_response,
)
from deepwsr.errors import AppError, ErrorCode

FULL_FIXTURE: dict[str, object] = {
    "id": "resp_abc123",
    "object": "response",
    "status": "completed",
    "output": [
        {
            "id": "ws_1",
            "type": "web_search_call",
            "status": "completed",
            "search_uid": "search_uid_9f2a",
        },
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "content": [
                {
                    "type": "output_text",
                    "text": "DeepSeek 发布了新版本模型。",
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url": "https://example.com/deepseek-news",
                            "title": "DeepSeek 官方新闻",
                        }
                    ],
                }
            ],
        },
    ],
    "usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
}

DEEPSEEK_SHAPE_FIXTURE: dict[str, object] = {
    "output": [
        {
            "id": "call_00_abc",
            "type": "web_search_call",
            "status": "completed",
            "action": {"type": "search", "queries": ["query one", "query two"]},
        },
        {
            "id": "msg_1",
            "type": "message",
            "content": [{"type": "output_text", "text": "answer", "annotations": []}],
        },
    ]
}


# ── parse_response ──────────────────────────────────────────────────────────


def test_parse_full_response() -> None:
    result = parse_response(query="DeepSeek 新闻", data=FULL_FIXTURE)

    assert result.query == "DeepSeek 新闻"
    assert result.answer == "DeepSeek 发布了新版本模型。"
    assert result.citations == [
        Citation(url="https://example.com/deepseek-news", title="DeepSeek 官方新闻")
    ]
    assert result.calls == [WebSearchCall(status="completed", search_uid="search_uid_9f2a")]
    assert result.usage["input_tokens"] == 100
    assert result.raw is FULL_FIXTURE


def test_parse_deepseek_web_search_call_shape() -> None:
    """DeepSeek returns action.queries instead of OpenAI's search_uid."""
    result = parse_response(query="q", data=DEEPSEEK_SHAPE_FIXTURE)

    assert result.calls == [WebSearchCall(status="completed", queries=["query one", "query two"])]
    assert result.answer == "answer"


def test_parse_ignores_unknown_items_and_joins_text_blocks() -> None:
    data: dict[str, object] = {
        "output": [
            {"id": "reason_1", "type": "reasoning", "summary": [{"text": "thinking..."}]},
            {"id": "msg_1", "type": "message", "content": [{"type": "input_text", "text": "nope"}]},
            {"id": "ws_1", "type": "web_search_call", "status": "in_progress"},
            "not-a-dict",
            {
                "id": "msg_3",
                "type": "message",
                "content": [
                    {"type": "output_text", "text": "first", "annotations": []},
                    {"type": "output_text", "text": "second", "annotations": []},
                ],
            },
        ]
    }

    result = parse_response(query="q", data=data)

    assert result.answer == "first\nsecond"
    assert result.citations == []
    assert result.calls == [WebSearchCall(status="in_progress")]


def test_parse_rejects_missing_output() -> None:
    with pytest.raises(ValueError, match="missing 'output' list"):
        parse_response(query="q", data={"status": "failed"})


# ── DeepSeekClient (respx) ──────────────────────────────────────────────────


@respx.mock
async def test_web_search_payload_and_response() -> None:
    route = respx.post("https://api.deepseek.com/responses").mock(
        return_value=httpx.Response(200, json=FULL_FIXTURE)
    )

    client = DeepSeekClient("test-key")
    result = await client.web_search("some query")

    payload = json.loads(route.calls.last.request.content)
    assert payload["model"] == "deepseek-v4-flash"
    assert payload["input"] == "some query"
    assert payload["tools"] == [{"type": "web_search"}]
    assert payload["tool_choice"] == {"type": "web_search"}
    assert result.answer == "DeepSeek 发布了新版本模型。"
    await client.aclose()


@respx.mock
async def test_web_search_force_search_false_omits_tool_choice() -> None:
    route = respx.post("https://api.deepseek.com/responses").mock(
        return_value=httpx.Response(200, json=FULL_FIXTURE)
    )

    client = DeepSeekClient("test-key")
    await client.web_search("q", force_search=False)

    payload = json.loads(route.calls.last.request.content)
    assert "tool_choice" not in payload
    await client.aclose()


@respx.mock
async def test_synthesize_payload_carries_context_in_instructions() -> None:
    route = respx.post("https://api.deepseek.com/responses").mock(
        return_value=httpx.Response(200, json=FULL_FIXTURE)
    )

    client = DeepSeekClient("test-key")
    result = await client.synthesize("q", context="[1] title\nurl\ncontent")

    payload = json.loads(route.calls.last.request.content)
    assert "tools" not in payload
    assert "tool_choice" not in payload
    assert payload["instructions"].endswith("[1] title\nurl\ncontent")
    assert result.answer == "DeepSeek 发布了新版本模型。"
    await client.aclose()


@respx.mock
async def test_synthesize_force_search_adds_tools_and_tool_choice() -> None:
    route = respx.post("https://api.deepseek.com/responses").mock(
        return_value=httpx.Response(200, json=FULL_FIXTURE)
    )

    client = DeepSeekClient("test-key")
    result = await client.synthesize("q", context="ctx", force_search=True)

    payload = json.loads(route.calls.last.request.content)
    assert payload["tools"] == [{"type": "web_search"}]
    assert payload["tool_choice"] == {"type": "web_search"}
    assert payload["instructions"].endswith("ctx")
    assert result.answer == "DeepSeek 发布了新版本模型。"
    assert result.citations[0].url == "https://example.com/deepseek-news"
    await client.aclose()


@respx.mock
async def test_http_error_mapping() -> None:
    respx.post("https://api.deepseek.com/responses").mock(
        return_value=httpx.Response(401, json={"error": {"message": "invalid api key"}})
    )
    client = DeepSeekClient("bad-key")
    with pytest.raises(AppError) as excinfo:
        await client.web_search("q")
    err = excinfo.value
    assert err.code is ErrorCode.DEEPSEEK_UNAVAILABLE
    assert not err.retryable
    assert err.details["status_code"] == 401
    await client.aclose()


@respx.mock
async def test_server_error_is_retryable() -> None:
    respx.post("https://api.deepseek.com/responses").mock(
        return_value=httpx.Response(500, json={"error": {"message": "boom"}})
    )
    client = DeepSeekClient("key")
    with pytest.raises(AppError) as excinfo:
        await client.web_search("q")
    assert excinfo.value.retryable
    await client.aclose()


@respx.mock
async def test_transport_error_is_retryable() -> None:
    respx.post("https://api.deepseek.com/responses").mock(
        side_effect=httpx.ConnectTimeout("connection timed out")
    )
    client = DeepSeekClient("key")
    with pytest.raises(AppError) as excinfo:
        await client.web_search("q")
    assert excinfo.value.code is ErrorCode.DEEPSEEK_UNAVAILABLE
    assert excinfo.value.retryable
    await client.aclose()


@respx.mock
async def test_non_json_body_is_invalid_response() -> None:
    respx.post("https://api.deepseek.com/responses").mock(
        return_value=httpx.Response(200, text="<html>not json</html>")
    )
    client = DeepSeekClient("key")
    with pytest.raises(AppError) as excinfo:
        await client.web_search("q")
    assert excinfo.value.code is ErrorCode.UPSTREAM_INVALID_RESPONSE
    assert not excinfo.value.retryable
    await client.aclose()
