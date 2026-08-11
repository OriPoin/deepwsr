from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from wsr.errors import AppError, ErrorCode
from wsr.models import ReadResponse

CrawlerFactory = Callable[[], Awaitable[Any]]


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
            browser_config["cdp_url"] = self._cdp_url
        return AsyncWebCrawler(config=BrowserConfig(**browser_config))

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
            raise AppError(
                ErrorCode.URL_FETCH_FAILED,
                f"crawl4ai failed to fetch {url}: {exc}",
                retryable=True,
            ) from exc

        if not result.success:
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

    async def aclose(self) -> None:
        if self._crawler is not None:
            try:
                await self._crawler.close()
            finally:
                self._crawler = None
