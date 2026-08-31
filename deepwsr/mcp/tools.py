import json
import logging

from mcp.types import CallToolResult, TextContent

from deepwsr.config import Settings
from deepwsr.errors import AppError
from deepwsr.models import SearchMode
from deepwsr.services.reader import UrlReader
from deepwsr.services.search import SearchService

logger = logging.getLogger(__name__)

_SEARCH_MODE_JSON = {"fast": "fast", "deep": "deep"}


def _ok_result(payload: dict[str, object]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]
    )


def _error_result(exc: Exception) -> CallToolResult:
    if isinstance(exc, AppError):
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(exc.to_dict(), ensure_ascii=False))],
            isError=True,
        )
    return CallToolResult(
        content=[
            TextContent(type="text", text=json.dumps({"error": str(exc)}, ensure_ascii=False))
        ],
        isError=True,
    )


async def handle_web_search(
    search_service: SearchService,
    query: str,
    mode: str = "fast",
    num_results: int | None = None,
) -> CallToolResult:
    """Two-tier web search. fast = DeepSeek web_search answer; deep = WDAPM
    structured results + DeepSeek synthesis."""
    try:
        search_mode = SearchMode(_SEARCH_MODE_JSON.get(mode, "fast"))
        response = await search_service.search(query, mode=search_mode, num_results=num_results)
    except Exception as exc:
        return _error_result(exc)

    payload: dict[str, object] = {
        "query": response.query,
        "mode": response.mode.value,
        "answer": response.answer,
        "results": [
            {
                "title": r.title,
                "url": r.url,
                "content": r.content,
                "engine": r.engine,
                "score": r.score,
            }
            for r in response.results
        ],
        "search_queries": response.search_queries,
        "usage": response.usage,
        "citations": [{"url": c.url, "title": c.title} for c in response.citations],
    }
    return _ok_result(payload)


async def handle_url_read(reader: UrlReader, url: str) -> CallToolResult:
    """Fetch a URL and return its readable markdown content. Uses the shared
    logged-in Chrome (CDP) when configured, crawl4ai's local browser otherwise."""
    try:
        response = await reader.read(url)
    except Exception as exc:
        return _error_result(exc)

    return _ok_result(
        {
            "url": response.url,
            "title": response.title,
            "markdown": response.markdown,
            "status_code": response.status_code,
            "used_cdp": response.used_cdp,
        }
    )


def handle_instance_info(settings: Settings) -> CallToolResult:
    """Instance capabilities: search modes, engines, model, auth state."""
    return _ok_result(
        {
            "name": "deepwsr",
            "capabilities": {
                "web_search": bool(settings.deepseek_api_key),
                "deep_search": bool(
                    settings.deepseek_api_key and settings.wdapm_url and settings.wdapm_api_key
                ),
                "url_read": True,
            },
            "search_modes": ["fast", "deep"],
            "engines": {
                "fast": ["deepseek-web-search"],
                "deep": ["wdapm:tavily", "wdapm:exa", "deepseek-web-search"],
            },
            "model": settings.deepseek_model,
            "auth_required": bool(settings.deepwsr_token),
        }
    )
