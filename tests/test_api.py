from fastapi.testclient import TestClient

from deepwsr.config import Settings
from deepwsr.main import create_app
from deepwsr.models import ReadResponse, SearchMode, SearchResponse


class FakeSearchService:
    async def search(
        self, query: str, *, mode: SearchMode, num_results: int | None = None
    ) -> SearchResponse:
        return SearchResponse(query=query, mode=mode, answer="fake answer")

    async def aclose(self) -> None:
        pass


class FakeReader:
    async def read(self, url: str) -> ReadResponse:
        return ReadResponse(url=url, markdown="fake markdown")

    async def aclose(self) -> None:
        pass


def _make_app(token: str = "") -> TestClient:
    app = create_app(
        Settings(_env_file=None, deepseek_api_key="sk-test", deepwsr_token=token),  # type: ignore[call-arg]
        search_service=FakeSearchService(),  # type: ignore[arg-type]
        reader=FakeReader(),  # type: ignore[arg-type]
    )
    return TestClient(app, base_url="http://127.0.0.1")


_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1.0"},
    },
}


def test_health_endpoint() -> None:
    with _make_app() as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["capabilities"]["web_search"] is True


def test_v1_endpoints_are_gone() -> None:
    with _make_app() as client:
        search = client.post("/v1/search", json={"query": "x"})
        read = client.post("/v1/read", json={"url": "https://example.com"})

    assert search.status_code == 404
    assert read.status_code == 404


# ── DEEPWSR_TOKEN auth ──────────────────────────────────────────────────────


def test_auth_disabled_when_token_unset() -> None:
    with _make_app() as client:
        assert client.get("/health").status_code == 200
        assert (
            client.post(
                "/mcp/",
                json=_INITIALIZE,
                headers={"Accept": "application/json, text/event-stream"},
            ).status_code
            == 200
        )


def test_auth_requires_token_on_health() -> None:
    with _make_app(token="secret") as client:
        response = client.get("/health")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_auth_requires_token_on_mcp() -> None:
    with _make_app(token="secret") as client:
        response = client.post("/mcp/", json=_INITIALIZE)

    assert response.status_code == 401


def test_auth_rejects_wrong_token() -> None:
    with _make_app(token="secret") as client:
        response = client.get("/health", headers={"Authorization": "Bearer wrong"})

    assert response.status_code == 401


# ── MCP protocol ────────────────────────────────────────────────────────────


def test_mcp_initialize_handshake() -> None:
    with _make_app(token="secret") as client:
        response = client.post(
            "/mcp/",
            json=_INITIALIZE,
            headers={
                "Authorization": "Bearer secret",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )

    assert response.status_code == 200
    assert response.headers["mcp-session-id"]
    body = response.text
    assert '"serverInfo"' in body
    assert '"deepwsr"' in body


def test_mcp_tools_listed() -> None:
    with _make_app(token="secret") as client:
        init = client.post(
            "/mcp/",
            json=_INITIALIZE,
            headers={
                "Authorization": "Bearer secret",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        session_id = init.headers["mcp-session-id"]
        headers = {
            "Authorization": "Bearer secret",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Mcp-Session-Id": session_id,
        }
        response = client.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            headers=headers,
        )

    assert response.status_code == 200
    body = response.text
    assert "deepwsr_web_search" in body
    assert "deepwsr_url_read" in body
    assert "deepwsr_instance_info" in body


def _mcp_tool_call(
    client: TestClient,
    session_id: str,
    name: str,
    arguments: dict[str, object],
):
    return client.post(
        "/mcp/",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        headers={
            "Authorization": "Bearer secret",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Mcp-Session-Id": session_id,
        },
    )


def _mcp_init(client: TestClient) -> str:
    response = client.post(
        "/mcp/",
        json=_INITIALIZE,
        headers={
            "Authorization": "Bearer secret",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
    )
    return response.headers["mcp-session-id"]


def test_mcp_tool_call_web_search_transport() -> None:
    with _make_app(token="secret") as client:
        session_id = _mcp_init(client)
        response = _mcp_tool_call(client, session_id, "deepwsr_web_search", {"query": "q"})

    assert response.status_code == 200
    assert "fake answer" in response.text
    assert '"isError":false' in response.text


def test_mcp_tool_call_url_read_transport() -> None:
    with _make_app(token="secret") as client:
        session_id = _mcp_init(client)
        response = _mcp_tool_call(
            client, session_id, "deepwsr_url_read", {"url": "https://example.com"}
        )

    assert response.status_code == 200
    assert "fake markdown" in response.text
    assert '"isError":false' in response.text


def test_mcp_tool_call_instance_info_transport() -> None:
    with _make_app(token="secret") as client:
        session_id = _mcp_init(client)
        response = _mcp_tool_call(client, session_id, "deepwsr_instance_info", {})

    assert response.status_code == 200
    assert "deepwsr" in response.text


def test_mcp_tool_call_rejects_empty_query() -> None:
    with _make_app(token="secret") as client:
        session_id = _mcp_init(client)
        response = _mcp_tool_call(client, session_id, "deepwsr_web_search", {"query": ""})

    assert response.status_code == 200
    assert "Invalid params" in response.text or '"isError":true' in response.text
