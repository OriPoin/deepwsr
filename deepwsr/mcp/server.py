from __future__ import annotations

from typing import TYPE_CHECKING

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from deepwsr.config import Settings
from deepwsr.mcp.tools import handle_instance_info, handle_url_read, handle_web_search
from deepwsr.services.reader import UrlReader
from deepwsr.services.search import SearchService

if TYPE_CHECKING:
    pass


def create_mcp_instance(
    settings: Settings,
    search_service: SearchService,
    reader: UrlReader,
) -> FastMCP:
    """Create and return a FastMCP instance with the deepwsr tools registered."""

    mcp = FastMCP(
        name="deepwsr",
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False,
        ),
    )

    @mcp.tool(
        description=(
            "Web search with two tiers. mode='fast' (default): DeepSeek "
            "server-side web_search returns a synthesized answer with source "
            "citations inline. mode='deep': WDAPM (Tavily + Exa) structured "
            "results interleaved, then DeepSeek synthesizes an answer with "
            "[n] source markers; results list is included. num_results caps "
            "the deep-tier result list (1-100, default 20)."
        )
    )
    async def deepwsr_web_search(
        query: str,
        mode: str = "fast",
        num_results: int | None = None,
    ) -> object:
        return await handle_web_search(search_service, query, mode=mode, num_results=num_results)

    @mcp.tool(
        description=(
            "Fetch a URL and return readable markdown content. Uses the shared "
            "logged-in Chrome via CDP when CHROME_CDP_URL is configured (for "
            "Chinese social sites etc.), otherwise crawl4ai's own browser. "
            "Returns title, markdown, status_code, used_cdp."
        )
    )
    async def deepwsr_url_read(url: str) -> object:
        return await handle_url_read(reader, url)

    @mcp.tool(
        description=(
            "Instance capabilities: available search modes (fast/deep), engine "
            "backends, DeepSeek model, whether API auth is required."
        )
    )
    def deepwsr_instance_info() -> object:
        return handle_instance_info(settings)

    return mcp
