from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from wsr.errors import AppError, ErrorCode
from wsr.models import HealthResponse, ReadResponse, SearchMode, SearchResponse
from wsr.services.health import build_health
from wsr.services.reader import UrlReader
from wsr.services.search import SearchService

_bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def require_token(request: Request, credentials: Credentials) -> None:
    """Protect every route when DEEPWSR_TOKEN is set (all-API bearer auth)."""
    token = request.app.state.settings.deepwsr_token
    if not token:
        return
    if credentials is None or credentials.credentials != token:
        raise HTTPException(
            status_code=401,
            detail="invalid or missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


router = APIRouter(dependencies=[Depends(require_token)])


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    mode: SearchMode = SearchMode.FAST
    num_results: int | None = Field(default=None, ge=1, le=100)


class ReadRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def _require_http_scheme(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        return value


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    settings = request.app.state.settings
    return build_health(settings)


@router.post("/v1/search", response_model=SearchResponse)
async def search(request: Request, body: SearchRequest) -> SearchResponse:
    service: SearchService = request.app.state.search_service
    return await service.search(body.query, mode=body.mode, num_results=body.num_results)


@router.post("/v1/read", response_model=ReadResponse)
async def read(request: Request, body: ReadRequest) -> ReadResponse:
    reader: UrlReader = request.app.state.reader
    return await reader.read(body.url)


def app_error_handler(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):
        # Defensive: handler is registered for AppError only; never expected.
        return JSONResponse(
            status_code=500,
            content={"code": "internal-error", "message": str(exc), "retryable": False},
        )
    if exc.code is ErrorCode.URL_UNSUPPORTED:
        status_code = 400
    elif exc.retryable:
        status_code = 502
    else:
        status_code = 503
    return JSONResponse(status_code=status_code, content=exc.to_dict())
