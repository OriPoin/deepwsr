from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import ReadResponse

CrawlerFactory = Callable[[], Awaitable[Any]]


def rewrite_websocket_url(ws_url: str, cdp_endpoint: str) -> str:
    """Rebind a Chrome-advertised ws URL to the CDP endpoint the client can reach.

    Chrome's /json/version advertises ws://127.0.0.1:9223 (container-local);
    the cdp-proxy at http://<host>:9222 forwards with a Host rewrite, so the
    websocket path must be re-hosted onto the proxy's address.
    """
    cdp_parts = urlparse(cdp_endpoint)
    ws_parts = urlparse(ws_url)
    return urlunparse(
        (
            "ws",
            cdp_parts.netloc,
            ws_parts.path,
            ws_parts.params,
            ws_parts.query,
            ws_parts.fragment,
        )
    )


class UrlReader:
    """URL content reader backed by crawl4ai.

    With ``cdp_url`` set, crawl4ai attaches to a persistent Chrome via CDP
    (browser_mode="custom" -> connect_over_cdp; logged-in sessions). Without it,
    crawl4ai launches its own local browser. A custom ``crawler_factory`` can be
    injected for tests.
    """

    def __init__(
        self,
        *,
        cdp_url: str | None = None,
        timeout: float = 30.0,
        max_content_bytes: int = 5 * 1024 * 1024,
        crawler_factory: CrawlerFactory | None = None,
    ) -> None:
        self._cdp_url = cdp_url
        self._timeout = timeout
        self._max_content_bytes = max_content_bytes
        self._factory = crawler_factory or self._default_factory
        self._crawler: Any | None = None

    async def _default_factory(self) -> Any:
        from crawl4ai import AsyncWebCrawler, BrowserConfig

        browser_config: dict[str, object] = {
            "headless": True,
            "verbose": False,
        }
        if self._cdp_url:
            browser_config["browser_mode"] = "custom"
            browser_config["cdp_url"] = await self._resolve_cdp_ws_url(self._cdp_url)
        return AsyncWebCrawler(config=BrowserConfig(**browser_config))

    async def _resolve_cdp_ws_url(self, cdp_url: str) -> str:
        """GET /json/version and rebind the advertised ws URL to the CDP proxy.

        Falls back to the raw cdp_url on any failure so the caller gets the
        upstream's own error instead of a confusing double failure.
        """
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{cdp_url}/json/version")
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError):
            return cdp_url
        ws_url = data.get("webSocketDebuggerUrl") if isinstance(data, dict) else None
        if not isinstance(ws_url, str) or not ws_url.startswith("ws://"):
            return cdp_url
        return rewrite_websocket_url(ws_url, cdp_url)

    async def _get_crawler(self) -> Any:
        if self._crawler is None:
            crawler = await self._factory()
            await crawler.start()
            self._crawler = crawler
        return self._crawler

    async def read(self, url: str) -> ReadResponse:
        from crawl4ai import CacheMode, CrawlerRunConfig

        crawler = await self._get_crawler()
        # page_timeout is in milliseconds; cap at 60s like crawl4ai's own limit.
        page_timeout_ms = min(int(self._timeout * 1000), 60_000)
        run_config = CrawlerRunConfig(
            cache_mode=CacheMode.BYPASS,
            page_timeout=page_timeout_ms,
            verbose=False,
        )
        try:
            result = await crawler.arun(url=url, config=run_config)
        except Exception as exc:  # crawl4ai raises on browser-level failures
            # Drop the dead crawler so the next call rebuilds a fresh one
            # (single-instance reuse would otherwise retry a closed connection).
            await self._reset_crawler()
            raise AppError(
                ErrorCode.URL_FETCH_FAILED,
                f"crawl4ai failed to fetch {url}: {exc}",
                retryable=True,
            ) from exc

        if not result.success:
            # crawl4ai folds browser-level failures (closed target, dead CDP
            # connection) into a failed result instead of raising; drop the
            # crawler so the next call rebuilds a fresh one.
            await self._reset_crawler()
            message = getattr(result, "error_message", None) or "unknown error"
            raise AppError(
                ErrorCode.URL_FETCH_FAILED,
                f"crawl4ai could not fetch {url}: {message}",
                retryable=True,
            )

        markdown = getattr(result, "markdown", None) or ""
        markdown = markdown[: self._max_content_bytes]
        metadata = getattr(result, "metadata", None) or {}
        title = metadata.get("title") if isinstance(metadata, dict) else None
        return ReadResponse(
            url=url,
            title=title if isinstance(title, str) else "",
            markdown=markdown,
            status_code=getattr(result, "status_code", None),
            used_cdp=self._cdp_url is not None,
        )

    async def _reset_crawler(self) -> None:
        if self._crawler is not None:
            with suppress(Exception):
                await self._crawler.close()
            self._crawler = None

    async def aclose(self) -> None:
        await self._reset_crawler()
