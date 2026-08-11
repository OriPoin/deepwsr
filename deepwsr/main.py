from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from deepwsr.api.routes import app_error_handler, router
from deepwsr.clients.deepseek import DeepSeekClient
from deepwsr.clients.wdapm import WdapmClient
from deepwsr.config import Settings
from deepwsr.errors import AppError
from deepwsr.mcp.server import create_mcp_instance
from deepwsr.services.reader import UrlReader
from deepwsr.services.search import SearchService


class TokenAuthMiddleware(BaseHTTPMiddleware):
    """All-API bearer auth: when DEEPWSR_TOKEN is set, every endpoint (incl.
    /health and the mounted /mcp app) requires `Authorization: Bearer <token>`."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        token = request.app.state.settings.deepwsr_token
        if token:
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {token}":
                return JSONResponse(
                    status_code=401,
                    content={"code": "unauthorized", "message": "invalid or missing bearer token"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return await call_next(request)


def create_app(
    settings: Settings | None = None,
    *,
    search_service: SearchService | None = None,
    reader: UrlReader | None = None,
) -> FastAPI:
    """App factory. Services are built from settings unless injected (tests)."""
    settings = settings or Settings()

    owned_search = search_service is None
    owned_reader = reader is None
    if search_service is None:
        deepseek = DeepSeekClient(
            settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            model=settings.deepseek_model,
            timeout=settings.deepseek_timeout_seconds,
        )
        wdapm: WdapmClient | None = None
        if settings.wdapm_url and settings.wdapm_api_key:
            wdapm = WdapmClient(
                settings.wdapm_url, settings.wdapm_api_key, settings.wdapm_timeout_seconds
            )
        search_service = SearchService(deepseek, wdapm, deep_max_results=settings.deep_max_results)
    if reader is None:
        reader = UrlReader(
            cdp_url=settings.chrome_cdp_url or None,
            timeout=settings.crawl_timeout_seconds,
            max_content_bytes=settings.crawl_max_content_bytes,
        )

    mcp = create_mcp_instance(settings, search_service, reader)
    mcp_asgi = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Mounted Starlette apps don't get their own lifespan, so the MCP
        # session manager's task group must be started explicitly.
        async with mcp.session_manager.run():
            yield
            if owned_search:
                await search_service.aclose()
            if owned_reader:
                await reader.aclose()

    app = FastAPI(title="deepwsr", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.search_service = search_service
    app.state.reader = reader
    app.add_middleware(TokenAuthMiddleware)
    app.add_exception_handler(AppError, app_error_handler)
    app.include_router(router)
    app.mount("/mcp", mcp_asgi)
    return app


app = create_app()
