from fastapi.testclient import TestClient

from wsr.config import Settings
from wsr.errors import AppError, ErrorCode
from wsr.main import create_app
from wsr.models import SearchMode, SearchResult
from wsr.services.reader import UrlReader
from wsr.services.search import SearchService


class FakeDeepSeek:
    async def web_search(self, query: str, **_: object) -> object:
        from wsr.clients.deepseek import WebSearchResponse

        return WebSearchResponse(query=query, answer=f"answer: {query}")

    async def synthesize(self, query: str, *, context: str) -> str:
        return f"deep: {query}"

    async def aclose(self) -> None:
        pass


class FakeWdapm:
    async def tavily_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        return [SearchResult(title="t", url="https://t.example", content="c", engine="tavily")]

    async def exa_search(self, query: str, *, max_results: int = 10) -> list[SearchResult]:
        return [SearchResult(title="e", url="https://e.example", content="c", engine="exa")]

    async def aclose(self) -> None:
        pass


class FakeCrawler:
    async def start(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def arun(self, url: str, config: object) -> object:
        return type(
            "FakeCrawlResult",
            (),
            {
                "success": True,
                "markdown": f"content of {url}",
                "status_code": 200,
                "metadata": {"title": "Fake Page"},
                "error_message": None,
            },
        )()


async def _crawler() -> FakeCrawler:
    return FakeCrawler()


def _make_app(
    *, wdapm: bool = True, mode: SearchMode = SearchMode.FAST, token: str = ""
) -> TestClient:
    deepseek = FakeDeepSeek()
    wdapm_client = FakeWdapm() if wdapm else None
    service = SearchService(deepseek, wdapm_client)  # type: ignore[arg-type]
    reader = UrlReader(crawler_factory=_crawler)
    app = create_app(
        Settings(_env_file=None, deepseek_api_key="sk-test", deepwsr_token=token),  # type: ignore[call-arg]
        search_service=service,  # type: ignore[arg-type]
        reader=reader,
    )
    return TestClient(app)


def test_health_endpoint() -> None:
    client = _make_app()

    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["capabilities"]["web_search"] is True


def test_search_fast_endpoint() -> None:
    client = _make_app()

    response = client.post("/v1/search", json={"query": "hello", "mode": "fast"})

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "fast"
    assert body["answer"] == "answer: hello"
    assert body["results"] == []


def test_search_deep_endpoint_returns_results() -> None:
    client = _make_app(mode=SearchMode.DEEP)

    response = client.post("/v1/search", json={"query": "hello", "mode": "deep"})

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "deep"
    assert body["answer"] == "deep: hello"
    assert len(body["results"]) == 2


def test_search_deep_without_wdapm_returns_503() -> None:
    client = _make_app(wdapm=False)

    response = client.post("/v1/search", json={"query": "hello", "mode": "deep"})

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "wdapm-unavailable"
    assert body["retryable"] is False


def test_search_rejects_empty_query() -> None:
    client = _make_app()

    response = client.post("/v1/search", json={"query": "", "mode": "fast"})

    assert response.status_code == 422


def test_read_endpoint() -> None:
    client = _make_app()

    response = client.post("/v1/read", json={"url": "https://example.com/page"})

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Fake Page"
    assert body["markdown"] == "content of https://example.com/page"
    assert body["status_code"] == 200


def test_read_rejects_non_http_url() -> None:
    client = _make_app()

    response = client.post("/v1/read", json={"url": "file:///etc/passwd"})

    assert response.status_code == 422


# ── DEEPWSR_TOKEN auth ──────────────────────────────────────────────────────


def test_auth_disabled_when_token_unset() -> None:
    client = _make_app()

    response = client.get("/health")

    assert response.status_code == 200


def test_auth_requires_token_on_every_endpoint() -> None:
    client = _make_app(token="secret")

    assert client.get("/health").status_code == 401
    assert client.post("/v1/search", json={"query": "x"}).status_code == 401
    assert client.post("/v1/read", json={"url": "https://example.com"}).status_code == 401


def test_auth_rejects_wrong_token() -> None:
    client = _make_app(token="secret")

    response = client.get("/health", headers={"Authorization": "Bearer wrong"})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_auth_accepts_correct_token() -> None:
    client = _make_app(token="secret")

    response = client.get("/health", headers={"Authorization": "Bearer secret"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"


def test_auth_accepts_correct_token_on_data_endpoints() -> None:
    client = _make_app(token="secret")

    response = client.post(
        "/v1/search",
        json={"query": "hello", "mode": "fast"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "answer: hello"


def test_app_error_handler_mapping() -> None:
    from wsr.main import create_app as create
    from wsr.services.reader import UrlReader

    class BoomService:
        async def search(self, query: str, **_: object) -> object:
            raise AppError(ErrorCode.URL_FETCH_FAILED, "boom", retryable=True)

        async def aclose(self) -> None:
            pass

    app = create(
        Settings(_env_file=None, deepseek_api_key="sk-test"),  # type: ignore[call-arg]
        search_service=BoomService(),  # type: ignore[arg-type]
        reader=UrlReader(crawler_factory=_crawler),
    )
    client = TestClient(app)

    response = client.post("/v1/search", json={"query": "x"})

    assert response.status_code == 502
    assert response.json()["code"] == "url-fetch-failed"
