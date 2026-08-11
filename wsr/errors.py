from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    DEEPSEEK_UNAVAILABLE = "deepseek-unavailable"
    WDAPM_UNAVAILABLE = "wdapm-unavailable"
    UPSTREAM_INVALID_RESPONSE = "upstream-invalid-response"
    BROWSER_UNAVAILABLE = "browser-unavailable"
    URL_FETCH_FAILED = "url-fetch-failed"
    URL_UNSUPPORTED = "url-unsupported"
    SEARCH_FAILED = "search-failed"


class AppError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.details is not None:
            d["details"] = self.details
        return d
