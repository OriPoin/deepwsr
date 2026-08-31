# Repository Guidelines

## Project Overview

deepwsr is a Python 3.12 Web Search & Retrieval **MCP server** (FastAPI + FastMCP). It gives LLM agents:

- `deepwsr_web_search(query, mode="fast"|"deep", num_results?)` — fast tier uses DeepSeek Responses API `web_search`; deep tier runs a first `web_search` round plus WDAPM (Tavily + Exa) in parallel, then a second forced-`web_search` DeepSeek pass synthesizes the answer.
- `deepwsr_url_read(url)` — crawl4ai fetch to clean markdown, optionally attaching to a shared logged-in Chrome via CDP (`CHROME_CDP_URL`).
- `deepwsr_instance_info()` — capabilities, engines, model, auth state.

The only non-MCP route is `GET /health`. When `DEEPWSR_TOKEN` is set, every endpoint (including `/health` and the mounted MCP app) requires `Authorization: Bearer <token>`.

## Architecture & Data Flow

Layers (all under `deepwsr/`):

- `main.py` — app factory + auth middleware + lifespan; owns service wiring.
- `api/` — FastAPI router and the `AppError` → HTTP status handler.
- `mcp/` — FastMCP instance and tool handlers (`server.py` registers tools, `tools.py` implements them).
- `services/` — business orchestration: `search.py`, `reader.py`, `health.py`.
- `clients/` — upstream HTTP clients: `deepseek.py`, `wdapm.py`.
- `config.py` / `models.py` / `errors.py` — settings, pydantic wire models, error taxonomy.

Data flow:

```text
MCP client ──POST /mcp/ (Bearer)──> FastAPI
  └─ deepwsr_web_search ─> SearchService
       ├─ fast: DeepSeekClient.web_search()
       └─ deep: DeepSeekClient.web_search() + WdapmClient.tavily_search() + exa_search()
                (asyncio.gather) ─> _interleave()
                ─> DeepSeekClient.synthesize(force_search=True)
  └─ deepwsr_url_read ─> UrlReader.read() ─> crawl4ai
       └─ CHROME_CDP_URL set: connect over CDP to nginx proxy :9222 -> Chrome :9223
GET /health ─> build_health(settings)   # config-derived, no network probes
```

Key invariants:

- `create_app()` is the only construction path; services are built from `Settings` unless injected (tests inject fakes). Ownership is tracked (`owned_search`/`owned_reader`) so the lifespan only closes injected-out services.
- Mounted FastMCP app does not run its own lifespan; `main.py` lifespan must start `mcp.session_manager.run()` (and keep it around the app lifetime).
- MCP returns JSON `{code, message, retryable[, details]}` on error with `isError=True`; HTTP returns 400 (unsupported), 502 (retryable), 503 (non-retryable), 500 (unexpected).

## Key Directories

| Path | Purpose |
|---|---|
| `deepwsr/` | Package root: `config.py`, `models.py`, `errors.py`, `main.py` |
| `deepwsr/api/` | HTTP surface: `routes.py` (`/health`, error handler) |
| `deepwsr/mcp/` | MCP surface: `server.py` (FastMCP + tool registration), `tools.py` (handlers) |
| `deepwsr/clients/` | Upstream clients: `deepseek.py` (Responses API), `wdapm.py` (Tavily/Exa gateway) |
| `deepwsr/services/` | Orchestration: `search.py`, `reader.py`, `health.py` |
| `tests/` | Pytest suite mirroring modules: `test_api.py`, `test_mcp.py`, `test_search.py`, `test_reader.py`, `test_deepseek.py`, `test_health.py` |
| `docker/chrome/` | Chrome sidecar image: entrypoint, watchdog, s6 nginx CDP proxy |

## Development Commands

Python 3.12 and `uv` are required; Docker is not required for tests.

```bash
uv sync                        # install locked deps (dev group included)
uv run pytest -q               # full test suite
uv run ruff check .            # lint
uv run ruff format --check .   # formatting (ruff format config exists)
uv run mypy deepwsr/           # type checks (strict=false)
docker compose up -d --build   # full stack: deepwsr 18080, wdapm 18081, chrome 3001/9222
```

Verify a running stack:

```bash
curl http://127.0.0.1:18080/health                                   # 401 when DEEPWSR_TOKEN set
curl -H "Authorization: Bearer $DEEPWSR_TOKEN" http://127.0.0.1:18080/health
```

## Code Conventions & Common Patterns

- **Imports/formatting**: every module starts with `from __future__ import annotations`; modern generics (`dict[str, object]`, `list[SearchResult]`, `X | None` — never `Optional[X]`); stdlib → third-party → `deepwsr.*` order; double quotes; line length 100; absolute `deepwsr.*` imports (all `__init__.py` files are empty, no re-exports).
- **Typing**: pydantic `BaseModel` for wire models with `Field(default_factory=...)` for mutable defaults; frozen `@dataclass` for internal client value objects; `StrEnum` for modes/error codes; keyword-only optional/config params (`def search(query, *, mode: SearchMode, num_results: int | None = None)`).
- **Error model**: raise `AppError(ErrorCode.<X>, message, retryable=..., details=...)` from upstream failures. Transport/timeout errors → retryable; malformed payloads → `UPSTREAM_INVALID_RESPONSE` retryable=False with `details={"raw": data}`. `ErrorCode` values are machine-readable lowercase slugs.
- **SSRF boundary**: `UrlReader.read()` passes every URL through `validate_public_http_url()` (`deepwsr/services/reader.py`); only public `http`/`https` destinations are allowed. Any new URL-consuming tool must reuse this guard.
- **Tests and env**: importing crawl4ai loads the local `.env` into `os.environ`, so `Settings(_env_file=None)` alone is not hermetic — tests that assert defaults must pass explicit empty values (`deepseek_api_key="", wdapm_api_key="", ...`).
- **License**: WTFPL 2.0 (`LICENSE`); `pyproject.toml` declares `license = "WTFPL"`.
- **Async ownership**: HTTP clients (`DeepSeekClient`, `WdapmClient`) lazily create `httpx.AsyncClient` on first use and expose `aclose()`; the app lifespan closes owned services. When adding a service, follow the same lazy-client + `aclose()` + `owned_*` pattern in `create_app`.
- **crawl4ai lazy import + self-heal**: `UrlReader` lazily imports crawl4ai, caches one crawler, and resets it on any `arun` exception or `result.success is False` so the next read rebuilds a fresh browser connection. Keep this invariant.
- **MCP tools**: `mcp/server.py` registers thin `@mcp.tool` wrappers; real logic lives in `mcp/tools.py` handlers that take services as parameters and return `CallToolResult` JSON via `_ok_result`/`_error_result`. New tools follow that split, plus coverage in `tests/test_mcp.py`.
- **Tests**: duck-typed fakes implement the interface (async methods + `aclose()`); injected with targeted `# type: ignore[arg-type]`. `Settings(_env_file=None, ...)` is used with `# type: ignore[call-arg]` to prevent `.env` loading. No pytest fixtures — module-level fakes/factories (`_make_app`, `_reader`, `_service`, `_payload`, `_settings`). HTTP mocking uses `respx` (`@respx.mock` / `with respx.mock`).

## Important Files

| File | Why |
|---|---|
| `deepwsr/main.py` | App factory, `TokenAuthMiddleware`, lifespan, module-level `app` singleton |
| `deepwsr/config.py` | `Settings(BaseSettings)`; all env vars and defaults |
| `deepwsr/models.py` | `SearchResponse`, `ReadResponse`, `HealthResponse`, etc. |
| `deepwsr/errors.py` | `ErrorCode` + `AppError.to_dict()` |
| `deepwsr/mcp/server.py` | FastMCP instance and the canonical tool signatures/descriptions |
| `deepwsr/mcp/tools.py` | Tool handlers; MCP JSON payload shapes |
| `deepwsr/services/reader.py` | CDP resolution (`_resolve_cdp_ws_url`), crawler lifecycle |
| `deepwsr/services/search.py` | Fast/deep dispatch, first-round search + WDAPM gather, interleave, forced-search synthesis, result cap (1–100) |
| `deepwsr/clients/deepseek.py` | Responses API payload parsing (`parse_response`) and HTTP error mapping |
| `pyproject.toml` | Deps, dev group, mypy/pytest config |
| `.ruff.toml` | Lint/format config: selects `E,F,I,N,W,UP,B,C4,SIM,T20`, excludes `docker` |
| `.env.example` | Every env var with default (secrets live only in git-ignored `.env`) |
| `docker-compose.yml` | 3-service stack and port overrides (`DEEPWSR_PORT`, `WDAPM_PORT`, `CHROME_UI_PORT`, `CHROME_CDP_PORT`) |

## Runtime/Tooling Preferences

- **Package manager**: `uv` with `uv.lock`; Python pinned `>=3.12,<3.13`. Never edit/regenerate the lockfile by hand; `uv sync --frozen` is the Docker build path.
- **Runtime**: FastAPI + uvicorn (`deepwsr.main:app`); pydantic-settings (`Settings`, no env prefix, reads `.env`); httpx + respx for tests.
- **Docker**: Linux x86-64 + Compose v2. App image deliberately has **no bundled browser**; crawling depends on the `chrome` sidecar. Sidecar runs an independent nginx CDP proxy (9222 → Chrome 9223) with Host header rewrite and `/json` ws-URL sub_filter; a watchdog kills the container after 2 consecutive CDP health failures (`restart: unless-stopped` recovers).
- **Security**: `DEEPWSR_TOKEN` guards all endpoints — required for any non-local deployment. CDP (9222) is unauthenticated and grants full browser control; do not expose it on multi-user hosts. WDAPM admin (18081) needs its admin password set on first run.
- **Compose defaults**: all published ports bind to `127.0.0.1`; remote exposure is an explicit reverse-proxy decision.
- **MCP DNS allowlist**: `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS` (comma-separated env vars) extend the FastMCP Host/Origin allowlist for public reverse-proxy hostnames.
- **Config precedence**: defaults in `deepwsr/config.py`; override through environment or `.env`; tests use `Settings(_env_file=None, ...)`.

## Testing & QA

- `uv run pytest -q` runs everything; `asyncio_mode = "auto"` in `pyproject.toml` (async tests still carry `@pytest.mark.asyncio`).
- Tests are behavior-level: payload shape, auth matrix, error mapping, retryable semantics, crawler reset/reuse. Keep them isolated (fakes/respx only, no network).
- Add tests for any new observable contract:
  - new MCP tool → `tests/test_mcp.py` payload + error cases;
  - new client/method → `tests/test_deepseek.py`-style respx tests with shared JSON fixtures;
  - service changes → `tests/test_search.py`/`tests/test_reader.py` recording fakes.
- Quality gates before commit: `ruff check .`, `ruff format --check .`, `mypy deepwsr/`, `pytest -q`.

## Repository State Note

The working tree contains an uncommitted CDP proxy migration: `docker/chrome/root/etc/nginx-cdp/` (nginx-based proxy) replaces the deleted `docker/chrome/cdp-fwd.py` / `cdp-proxy.py` files. Commit these changes before publishing; until then, touching `docker/chrome/` means the nginx + s6 layout, not the old Python proxies.