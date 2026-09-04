# deepwsr — Web Search & Retrieval

MCP server that gives LLMs two-tier web search and full-page retrieval.

- **Fast search** (`mode=fast`): DeepSeek server-side `web_search` (Responses API) returns a synthesized, cited answer — no SearXNG needed, one API key.
- **Deep search** (`mode=deep`): a first DeepSeek `web_search` round and WDAPM (Tavily + Exa, interleaved) gather context in parallel; a second DeepSeek pass with forced `web_search` synthesizes the final answer with `[n]` source markers.
- **URL reading**: crawl4ai fetches any URL into clean markdown. When `CHROME_CDP_URL` is set it attaches to a shared, logged-in Chrome via CDP (for Chinese social platforms: Zhihu, Weibo, Xiaohongshu, ...).

Exposed surface is intentionally minimal: `GET /health` and `POST /mcp/` (MCP Streamable HTTP). When `DEEPWSR_TOKEN` is set, every endpoint requires a bearer token.

## Architecture

```mermaid
flowchart LR
    LLM["MCP client / LLM agent"] -->|"POST /mcp/ (Bearer token)"| deepwsr["deepwsr<br/>FastAPI + FastMCP"]
    deepwsr -->|"deepwsr_web_search mode=fast<br/>Responses API web_search"| DS["DeepSeek API"]
    deepwsr -->|"deepwsr_web_search mode=deep<br/>first web_search round"| DS["DeepSeek API"]
    deepwsr -->|"deepwsr_web_search mode=deep<br/>Tavily + Exa (parallel)"| WD["WDAPM"]
    WD -->|"second synthesize<br/>(web_search forced)"| DS["DeepSeek API"]
    deepwsr -->|"deepwsr_url_read<br/>crawl4ai"| CH["Chrome sidecar<br/>CDP proxy (nginx) :9222"]
    CH -->|"logged-in sessions"| SITE["Social / JS-heavy sites"]
    deepwsr -->|"health"| H["GET /health"]
```

| Component | Role |
|-----------|------|
| deepwsr | FastAPI + FastMCP server: 3 MCP tools, all-API bearer auth |
| DeepSeek API | Fast tier: server-side web search + synthesis; deep tier: first `web_search` round, then a forced-`web_search` synthesis over WDAPM results (model `deepseek-v4-flash`, configurable) |
| WDAPM | Metasearch gateway providing Tavily and Exa compatible endpoints for the deep tier |
| Chrome sidecar | Persistent browser with GUI (port 3001) for logging into platforms; nginx CDP proxy on 9222 with Host-header rewrite and /json URL rewrite so containers can attach |

## Docker images

Prebuilt `:latest` images are published by CI (`.gitlab-ci.yml`) on `master` and tags — no local build needed:

```sh
# Global users (DockerHub)
docker pull oripoin/deepwsr:latest
docker pull oripoin/chrome:latest

# Users in China (mirror)
docker pull registry.oripoin.cn/library/deepwsr:latest
docker pull registry.oripoin.cn/library/chrome:latest
```

`docker-compose.yml` pins `image: oripoin/deepwsr:latest` / `oripoin/chrome:latest`. China-mirror users retag after pulling, then start without `--build`:

```sh
docker tag registry.oripoin.cn/library/deepwsr:latest oripoin/deepwsr:latest
docker tag registry.oripoin.cn/library/chrome:latest oripoin/chrome:latest
docker compose up -d
```

## Quick Start

Requires Docker with Compose v2. Linux x86-64 only (Chrome sidecar).

```bash
git clone <this repo>
cd deepwsr

cp .env.example .env
# fill DEEPSEEK_API_KEY (https://platform.deepseek.com)
# set DEEPWSR_TOKEN for any non-local deployment; empty = localhost-only dev auth is off

docker compose up -d --build
```

First run: open http://127.0.0.1:18081 (WDAPM), set an admin password, copy the **Platform API Key** into `WDAPM_API_KEY`, and add Tavily/Exa upstream accounts in the WDAPM admin UI. The `wdapm_data` and `chrome_config` Docker volumes persist both.

Login state for Chinese platforms (Zhihu, Weibo, Xiaohongshu, ...): open https://127.0.0.1:3001 (Chrome GUI) in your browser and sign in once; the session persists in the `chrome_config` volume and is reused by `deepwsr_url_read`.

Verify:

```bash
curl http://127.0.0.1:18080/health            # no token -> 401 when DEEPWSR_TOKEN set
curl -H "Authorization: Bearer $DEEPWSR_TOKEN" http://127.0.0.1:18080/health
```

## MCP Tools

Configure your MCP client to connect to `http://<host>:18080/mcp/` (trailing slash required) with an `Authorization: Bearer <DEEPWSR_TOKEN>` header (omit the header when the token is empty).

| Tool | Description |
|------|-------------|
| `deepwsr_web_search` | `query`, `mode` (`fast` default / `deep`), `num_results` (1–100, deep tier cap, default 20). Deep: first DeepSeek `web_search` round + WDAPM results, then a second forced-`web_search` synthesis; returns answer + structured results with `[n]` markers |
| `deepwsr_url_read` | `url` → markdown, title, status_code, used_cdp |
| `deepwsr_instance_info` | Capabilities: search modes, engine backends, model, auth state |

Example:

```
deepwsr_web_search(query="2026 WAIC 成果", mode="deep", num_results=10)
deepwsr_url_read(url="https://www.zhihu.com/hot")
```

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `DEEPSEEK_API_KEY` | — | DeepSeek API key (required for search) |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | Responses API base |
| `DEEPSEEK_MODEL` | `deepseek-v4-flash` | Model (only v4-flash supports web_search today) |
| `DEEPSEEK_TIMEOUT_SECONDS` | `60.0` | Upstream timeout |
| `DEEPWSR_TOKEN` | empty | When set, every endpoint requires `Authorization: Bearer <token>` |
| `MCP_ALLOWED_HOSTS` | empty | Comma-separated extra Host headers allowed by MCP DNS-rebinding protection |
| `MCP_ALLOWED_ORIGINS` | empty | Comma-separated extra Origins allowed by MCP DNS-rebinding protection |
| `WDAPM_URL` | `http://wdapm:8080` | WDAPM gateway (compose default) |
| `WDAPM_API_KEY` | — | WDAPM platform key |
| `CHROME_CDP_URL` | `http://chrome:9222` | Chrome CDP endpoint (compose default) |
| `CRAWL_TIMEOUT_SECONDS` | `30.0` | Per-page crawl timeout |
| `CRAWL_MAX_CONTENT_BYTES` | `5242880` | Markdown truncation cap |
| `DEEP_MAX_RESULTS` | `20` | Deep-tier result ceiling |

Compose ports are overridable: `DEEPWSR_PORT`, `WDAPM_PORT`, `CHROME_UI_PORT`, `CHROME_CDP_PORT`.

## Development

Host needs `uv` (Python 3.12). Docker not required for tests:

```bash
uv sync
uv run pytest -q
uv run ruff check .
uv run mypy deepwsr/
```

For URL reading outside Compose, either point `CHROME_CDP_URL` at a Chrome sidecar or install the crawl4ai browser assets (`playwright install chromium`); the published Docker image deliberately contains no browser.

## Security Notes

- `DEEPWSR_TOKEN` guards all endpoints when set; never run a non-local deployment without one.
- Compose binds all published ports (`DEEPWSR_PORT`, `WDAPM_PORT`, `CHROME_UI_PORT`, `CHROME_CDP_PORT`) to `127.0.0.1` by default. CDP is unauthenticated and grants full browser control; the WDAPM admin UI is unauthenticated until you set its admin password. For remote access, put the stack behind a secured reverse proxy and a token, rather than rebinding ports to `0.0.0.0`.
- `deepwsr_url_read` accepts only `http`/`https` URLs; loopback, private, link-local, and other non-public destinations are blocked.
- MCP DNS-rebinding protection is enabled for localhost and the Compose `deepwsr` host; remote hostnames must be added to `TransportSecuritySettings.allowed_hosts` / `allowed_origins` in `deepwsr/mcp/server.py`.

## License

WTFPL — see [LICENSE](LICENSE).
