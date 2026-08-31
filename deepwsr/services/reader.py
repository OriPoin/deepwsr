from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import ReadResponse

CrawlerFactory = Callable[[], Awaitable[Any]]


def validate_public_http_url(url: str) -> str:
    """Reject non-HTTP(S) schemes and non-public destinations (SSRF guard).

    Resolves the hostname once and blocks loopback, private, link-local,
    multicast, reserved, and unspecified addresses. Redirects followed by
    crawl4ai are not re-validated here; this is the first security boundary.
    """
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise AppError(
            ErrorCode.URL_UNSUPPORTED,
            f"unsupported URL {url!r}: {exc}",
            retryable=False,
        ) from exc
    if parsed.scheme not in ("http", "https"):
        raise AppError(
            ErrorCode.URL_UNSUPPORTED,
            f"unsupported URL scheme {parsed.scheme!r} (only http/https allowed)",
            retryable=False,
        )
    hostname = parsed.hostname
    if not hostname:
        raise AppError(ErrorCode.URL_UNSUPPORTED, "URL has no hostname", retryable=False)
    default_port = 443 if parsed.scheme == "https" else 80
    try:
        addresses = socket.getaddrinfo(
            hostname, parsed.port or default_port, proto=socket.IPPROTO_TCP
        )
    except socket.gaierror as exc:
        raise AppError(
            ErrorCode.URL_UNSUPPORTED,
            f"cannot resolve host {hostname!r}",
            retryable=False,
        ) from exc
    for address in addresses:
        ip = str(address[4][0])
        if not _is_public_ip(ip):
            raise AppError(
                ErrorCode.URL_UNSUPPORTED,
                f"blocked non-public destination {ip}",
                retryable=False,
            )
    return url


def _is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate at a UTF-8 byte boundary without exceeding max_bytes."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _crawl_retryable(status_code: object) -> bool:
    """Retry transport/5xx/rate-limit outcomes; permanent 4xx are not retryable."""
    if not isinstance(status_code, int):
        return True
    return status_code in (408, 429) or status_code >= 500


def rewrite_websocket_url(ws_url: str, cdp_endpoint: str) -> str:
    """Rebind a Chrome-advertised ws URL to the CDP endpoint the client can reach.

    Chrome's /json/version advertises ws://127.0.0.1:9223 (container-local);
    the nginx CDP proxy at http://<host>:9222 rewrites it to the caller's Host,
    but this rebind stays as defense in depth for clients whose Host was not
    propagated (e.g. direct 127.0.0.1 access or non-proxying paths).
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
        self._lock = asyncio.Lock()

    async def _default_factory(self) -> Any:
        from crawl4ai import AsyncWebCrawler, BrowserConfig

        browser_config: dict[str, object] = {
            "headless": True,
            "verbose": False,
        }
        if self._cdp_url:
            browser_config["browser_mode"] = "custom"
            browser_config["cdp_url"] = await self._resolve_cdp_ws_url(self._cdp_url)
            browser_config["cdp_cleanup_on_close"] = True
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
        url = validate_public_http_url(url)
        async with self._lock:
            return await self._read_locked(url)

    async def _read_locked(self, url: str) -> ReadResponse:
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
            status_code = getattr(result, "status_code", None)
            raise AppError(
                ErrorCode.URL_FETCH_FAILED,
                f"crawl4ai could not fetch {url}: {message}",
                retryable=_crawl_retryable(status_code),
                details={"status_code": status_code},
            )

        markdown = getattr(result, "markdown", None) or ""
        markdown = _truncate_utf8(markdown, self._max_content_bytes)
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
        async with self._lock:
            await self._reset_crawler()
