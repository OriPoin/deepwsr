from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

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

    default_hosts = [
        "127.0.0.1",
        "127.0.0.1:*",
        "localhost",
        "localhost:*",
        "[::1]",
        "[::1]:*",
        "deepwsr",
        "deepwsr:*",
    ]
    default_origins = [
        "http://127.0.0.1",
        "http://127.0.0.1:*",
        "http://localhost",
        "http://localhost:*",
        "http://[::1]",
        "http://[::1]:*",
        "http://deepwsr",
        "http://deepwsr:*",
    ]
    extra_hosts = [h.strip() for h in settings.mcp_allowed_hosts.split(",") if h.strip()]
    extra_origins = [o.strip() for o in settings.mcp_allowed_origins.split(",") if o.strip()]
    allowed_hosts = default_hosts + extra_hosts + [f"{h}:*" for h in extra_hosts]
    allowed_origins = default_origins + extra_origins + [f"{o}:*" for o in extra_origins]

    mcp = FastMCP(
        name="deepwsr",
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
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
        query: Annotated[str, Field(min_length=1, max_length=500)],
        mode: Literal["fast", "deep"] = "fast",
        num_results: Annotated[int | None, Field(ge=1, le=100)] = None,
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
    async def deepwsr_url_read(url: Annotated[str, Field(min_length=1, max_length=2048)]) -> object:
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
