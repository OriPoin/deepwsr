from __future__ import annotations

from deepwsr.config import Settings
from deepwsr.models import ComponentStatus, HealthResponse


def build_health(settings: Settings) -> HealthResponse:
    """Component health from configuration (no network probes in the skeleton)."""

    deepseek_ok = bool(settings.deepseek_api_key)
    wdapm_ok = bool(settings.wdapm_url and settings.wdapm_api_key)

    components: dict[str, ComponentStatus] = {
        "deepseek": ComponentStatus(
            status="ok" if deepseek_ok else "degraded",
            details={"model": settings.deepseek_model},
        ),
        "wdapm": ComponentStatus(
            status="ok" if wdapm_ok else "disabled",
            details={"url": settings.wdapm_url or "(unset)"},
        ),
        "browser": ComponentStatus(
            status="ok" if settings.chrome_cdp_url else "embedded",
            details={"cdp_url": settings.chrome_cdp_url or "(unset - crawl4ai local browser)"},
        ),
    }

    return HealthResponse(
        status="ok" if deepseek_ok else "degraded",
        capabilities={
            "web_search": deepseek_ok,
            "deep_search": deepseek_ok and wdapm_ok,
            "url_read": True,
        },
        components=components,
    )
