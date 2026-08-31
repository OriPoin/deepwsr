import httpx
import pytest
import respx

from deepwsr.errors import AppError, ErrorCode
from deepwsr.models import ReadResponse
from deepwsr.services.reader import UrlReader, rewrite_websocket_url, validate_public_http_url

_VALID_URL = "http://93.184.216.34"


def test_rewrite_websocket_url_rebinds_host() -> None:
    ws = "ws://127.0.0.1:9223/devtools/browser/abc123"

    rewritten = rewrite_websocket_url(ws, "http://chrome:9222")

    assert rewritten == "ws://chrome:9222/devtools/browser/abc123"


def test_rewrite_websocket_url_preserves_path_and_query() -> None:
    ws = "ws://127.0.0.1:9223/devtools/browser/abc?token=1#frag"

    rewritten = rewrite_websocket_url(ws, "http://cdp.example:9222")

    assert rewritten == "ws://cdp.example:9222/devtools/browser/abc?token=1#frag"


# ── SSRF URL validation ──────────────────────────────────────────────────────


def test_validate_public_http_url_accepts_public_ip() -> None:
    assert validate_public_http_url("http://93.184.216.34/") == "http://93.184.216.34/"


def test_validate_public_http_url_rejects_file_scheme() -> None:
    with pytest.raises(AppError) as excinfo:
        validate_public_http_url("file:///etc/passwd")

    assert excinfo.value.code is ErrorCode.URL_UNSUPPORTED
    assert excinfo.value.retryable is False


def test_validate_public_http_url_rejects_loopback() -> None:
    with pytest.raises(AppError) as excinfo:
        validate_public_http_url("http://127.0.0.1:8080/health")

    assert excinfo.value.code is ErrorCode.URL_UNSUPPORTED
    assert "blocked non-public destination" in excinfo.value.message


def test_validate_public_http_url_rejects_private_ip() -> None:
    with pytest.raises(AppError) as excinfo:
        validate_public_http_url("http://10.0.0.1/")

    assert excinfo.value.code is ErrorCode.URL_UNSUPPORTED


def test_validate_public_http_url_rejects_link_local() -> None:
    with pytest.raises(AppError) as excinfo:
        validate_public_http_url("http://169.254.169.254/latest/meta-data/")

    assert excinfo.value.code is ErrorCode.URL_UNSUPPORTED


async def test_read_rejects_private_url_before_crawl() -> None:
    reader, crawler = _reader(FakeResult())

    with pytest.raises(AppError) as excinfo:
        await reader.read("http://127.0.0.1:8080/health")

    assert excinfo.value.code is ErrorCode.URL_UNSUPPORTED
    assert crawler.arun_calls == []


class FakeResult:
    def __init__(
        self,
        *,
        success: bool = True,
        markdown: str = "page content",
        status_code: int = 200,
        metadata: dict[str, object] | None = None,
        error_message: str | None = None,
    ) -> None:
        self.success = success
        self.markdown = markdown
        self.status_code = status_code
        self.metadata = metadata
        self.error_message = error_message


class FakeCrawler:
    def __init__(self, result: FakeResult, *, fail_on_arun: bool = False) -> None:
        self.result = result
        self.fail_on_arun = fail_on_arun
        self.started = False
        self.closed = False
        self.arun_calls: list[tuple[str, object]] = []

    async def start(self) -> None:
        self.started = True

    async def close(self) -> None:
        self.closed = True

    async def arun(self, url: str, config: object) -> FakeResult:
        self.arun_calls.append((url, config))
        if self.fail_on_arun:
            raise RuntimeError("browser crashed")
        return self.result


def _reader(
    result: FakeResult, *, fail_on_arun: bool = False, **kwargs: object
) -> tuple[UrlReader, FakeCrawler]:
    crawler = FakeCrawler(result, fail_on_arun=fail_on_arun)
    reader = UrlReader(crawler_factory=lambda: _async(crawler), **kwargs)
    return reader, crawler


async def _async(value: FakeCrawler) -> FakeCrawler:
    return value


@pytest.mark.asyncio
async def test_read_success_maps_result_fields() -> None:
    result = FakeResult(
        markdown="hello world",
        status_code=200,
        metadata={"title": "Example Page"},
    )
    reader, crawler = _reader(result, cdp_url="http://chrome:9222")

    response = await reader.read(f"{_VALID_URL}/page")

    assert isinstance(response, ReadResponse)
    assert response.url == f"{_VALID_URL}/page"
    assert response.title == "Example Page"
    assert response.markdown == "hello world"
    assert response.status_code == 200
    assert response.used_cdp is True
    assert crawler.started
    assert len(crawler.arun_calls) == 1
    url, config = crawler.arun_calls[0]
    assert url == f"{_VALID_URL}/page"
    assert type(config).__name__ == "CrawlerRunConfig"
    assert config.page_timeout == 30000  # seconds -> ms conversion
    assert config.cache_mode is not None
    await reader.aclose()
    assert crawler.closed


@pytest.mark.asyncio
async def test_read_without_cdp_reports_embedded_browser() -> None:
    reader, _ = _reader(FakeResult(markdown="x"))

    response = await reader.read(_VALID_URL)

    assert response.used_cdp is False


@pytest.mark.asyncio
async def test_read_truncates_markdown_to_max_content_bytes() -> None:
    reader, _ = _reader(FakeResult(markdown="a" * 5000), max_content_bytes=100)

    response = await reader.read(_VALID_URL)

    assert len(response.markdown) == 100


async def test_read_truncates_multibyte_markdown_at_byte_boundary() -> None:
    reader, _ = _reader(FakeResult(markdown="汉" * 5000), max_content_bytes=100)

    response = await reader.read(_VALID_URL)

    assert len(response.markdown.encode("utf-8")) <= 100
    assert response.markdown


@pytest.mark.asyncio
async def test_read_http_4xx_failure_not_retryable() -> None:
    reader, _ = _reader(
        FakeResult(success=False, error_message="403 Forbidden", status_code=403),
    )

    with pytest.raises(AppError) as excinfo:
        await reader.read(f"{_VALID_URL}/blocked")

    assert excinfo.value.code is ErrorCode.URL_FETCH_FAILED
    assert excinfo.value.retryable is False
    assert "403 Forbidden" in excinfo.value.message


async def test_read_server_error_is_retryable() -> None:
    reader, _ = _reader(
        FakeResult(success=False, error_message="upstream exploded", status_code=503),
    )

    with pytest.raises(AppError) as excinfo:
        await reader.read(_VALID_URL)

    assert excinfo.value.code is ErrorCode.URL_FETCH_FAILED
    assert excinfo.value.retryable is True


async def test_read_unknown_status_is_retryable() -> None:
    reader, _ = _reader(FakeResult(success=False, error_message="boom", status_code=None))

    with pytest.raises(AppError) as excinfo:
        await reader.read(_VALID_URL)

    assert excinfo.value.retryable is True


@pytest.mark.asyncio
async def test_read_browser_crash_raises_app_error() -> None:
    reader, _ = _reader(FakeResult(), fail_on_arun=True)

    with pytest.raises(AppError) as excinfo:
        await reader.read("https://example.com")

    assert excinfo.value.code is ErrorCode.URL_FETCH_FAILED
    assert "browser crashed" in excinfo.value.message


@pytest.mark.asyncio
async def test_resolve_cdp_ws_url_rewrites_advertised_endpoint() -> None:
    with respx.mock:
        respx.get("http://chrome:9222/json/version").mock(
            return_value=httpx.Response(
                200,
                json={"webSocketDebuggerUrl": "ws://127.0.0.1:9223/devtools/browser/abc"},
            )
        )
        reader = UrlReader()

        resolved = await reader._resolve_cdp_ws_url("http://chrome:9222")

    assert resolved == "ws://chrome:9222/devtools/browser/abc"


@pytest.mark.asyncio
async def test_resolve_cdp_ws_url_falls_back_on_error() -> None:
    with respx.mock:
        respx.get("http://chrome:9222/json/version").mock(
            return_value=httpx.Response(500, text="boom")
        )
        reader = UrlReader()

        resolved = await reader._resolve_cdp_ws_url("http://chrome:9222")

    assert resolved == "http://chrome:9222"


@pytest.mark.asyncio
async def test_browser_crash_resets_crawler_for_next_call() -> None:
    """A browser-level crash drops the dead crawler; the next read rebuilds it."""

    class FlakyCrawler:
        def __init__(self, fail: bool) -> None:
            self.fail = fail
            self.started = False
            self.closed = False

        async def start(self) -> None:
            self.started = True

        async def close(self) -> None:
            self.closed = True

        async def arun(self, url: str, config: object) -> FakeResult:
            if self.fail:
                self.fail = False
                raise RuntimeError("browser crashed")
            return FakeResult(markdown="recovered")

    first = FlakyCrawler(fail=True)
    second = FlakyCrawler(fail=False)
    state = {"count": 0}

    async def factory() -> FlakyCrawler:
        state["count"] += 1
        return first if state["count"] == 1 else second

    reader = UrlReader(crawler_factory=factory)  # type: ignore[arg-type]

    with pytest.raises(AppError) as excinfo:
        await reader.read(f"{_VALID_URL}/1")
    assert excinfo.value.code is ErrorCode.URL_FETCH_FAILED

    response = await reader.read(f"{_VALID_URL}/2")

    assert response.markdown == "recovered"
    assert first.closed  # dead crawler was closed
    assert second.started  # fresh crawler was created
    await reader.aclose()


@pytest.mark.asyncio
async def test_failed_result_resets_crawler_for_next_call() -> None:
    """A failed crawl result (closed target folded into result, no raise)
    drops the crawler; the next read rebuilds it."""

    class FlakyCrawler:
        def __init__(self, fail: bool) -> None:
            self.fail = fail
            self.started = False
            self.closed = False

        async def start(self) -> None:
            self.started = True

        async def close(self) -> None:
            self.closed = True

        async def arun(self, url: str, config: object) -> FakeResult:
            if self.fail:
                self.fail = False
                return FakeResult(
                    success=False,
                    error_message="BrowserContext.new_page: browser has been closed",
                )
            return FakeResult(markdown="recovered")

    first = FlakyCrawler(fail=True)
    second = FlakyCrawler(fail=False)
    state = {"count": 0}

    async def factory() -> FlakyCrawler:
        state["count"] += 1
        return first if state["count"] == 1 else second

    reader = UrlReader(crawler_factory=factory)  # type: ignore[arg-type]

    with pytest.raises(AppError) as excinfo:
        await reader.read(f"{_VALID_URL}/1")
    assert excinfo.value.code is ErrorCode.URL_FETCH_FAILED
    assert "browser has been closed" in str(excinfo.value)

    response = await reader.read(f"{_VALID_URL}/2")

    assert response.markdown == "recovered"
    assert first.closed
    assert second.started
    await reader.aclose()


@pytest.mark.asyncio
async def test_reader_reuses_crawler_instance() -> None:
    reader, crawler = _reader(FakeResult())

    await reader.read(f"{_VALID_URL}/1")
    await reader.read(f"{_VALID_URL}/2")

    assert len(crawler.arun_calls) == 2
    assert crawler.started
