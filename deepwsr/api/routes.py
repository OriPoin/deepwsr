from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import HealthResponse
from deepwsr.services.health import build_health

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    settings = request.app.state.settings
    return build_health(settings)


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
