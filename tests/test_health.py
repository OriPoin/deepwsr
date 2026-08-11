from deepwsr.config import Settings
from deepwsr.models import ComponentStatus, HealthResponse
from deepwsr.services.health import build_health


def _settings(**kwargs: object) -> Settings:
    return Settings(_env_file=None, **kwargs)  # type: ignore[call-arg]


def test_health_without_deepseek_key_is_degraded() -> None:
    health = build_health(_settings(deepseek_api_key=""))

    assert isinstance(health, HealthResponse)
    assert health.status == "degraded"
    assert health.capabilities == {"web_search": False, "deep_search": False, "url_read": True}
    assert health.components["deepseek"].status == "degraded"
    assert health.components["wdapm"].status == "disabled"


def test_health_with_key_enables_web_search() -> None:
    health = build_health(_settings(deepseek_api_key="sk-test"))

    assert health.status == "ok"
    assert health.capabilities["web_search"] is True
    assert health.capabilities["deep_search"] is False
    assert health.components["deepseek"].details["model"] == "deepseek-v4-flash"


def test_health_with_wdapm_enables_deep_search() -> None:
    health = build_health(
        _settings(deepseek_api_key="sk-test", wdapm_url="http://wdapm:8080", wdapm_api_key="k")
    )

    assert health.capabilities["deep_search"] is True
    assert health.components["wdapm"].status == "ok"


def test_health_browser_component_reflects_cdp() -> None:
    health = build_health(
        _settings(deepseek_api_key="sk-test", chrome_cdp_url="http://chrome:9222")
    )

    assert health.components["browser"].status == "ok"
    assert health.components["browser"].details["cdp_url"] == "http://chrome:9222"


def test_health_component_status_shape() -> None:
    status = ComponentStatus(status="ok", details={"a": 1})
    assert status.details == {"a": 1}
