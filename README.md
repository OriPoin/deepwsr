# deepwsr — Web Search & Retrieval

MCP server that gives LLMs two-tier web search and full-page retrieval.

- **Fast search** (`mode=fast`): DeepSeek server-side `web_search` (Responses API) returns a synthesized, cited answer — no SearXNG needed, one API key.
- **Deep search** (`mode=deep`): WDAPM (Tavily + Exa) gathers structured results in parallel, they are interleaved by position, and DeepSeek synthesizes an answer with `[n]` source markers.
- **URL reading**: crawl4ai fetches any URL into clean markdown. When `CHROME_CDP_URL` is set it attaches to a shared, logged-in Chrome via CDP (for Chinese social platforms: Zhihu, Weibo, Xiaohongshu, ...).

Exposed surface is intentionally minimal: `GET /health` and `POST /mcp/` (MCP Streamable HTTP), everything guarded by a bearer token.

## Architecture

```mermaid
flowchart LR
    LLM[MCP client / LLM agent] -->|"POST /mcp/ (Bearer token)"| deepwsr[deepwsr<br/>FastAPI + FastMCP]
    deepwsr -->|"deepwsr_web_search mode=fast<br/>Responses API web_search"| DS[DeepSeek API]
    deepwsr -->|"deepwsr_web_search mode=deep<br/>Tavily + Exa (parallel)"| WD[WDAPM]
    WD -->|synthesis| DS
    deepwsr -->|"deepwsr_url_read<br/>crawl4ai"| CH[Chrome sidecar<br/>CDP proxy :9222]
    CH -->|"logged-in sessions"| SITE[Social / JS-heavy sites]
    deepwsr -->|"health"| H[GET /health]
```

| Component | Role |
|-----------|------|
| deepwsr | FastAPI + FastMCP server: 3 MCP tools, all-API bearer auth |
| DeepSeek API | Fast tier: server-side web search + synthesis; deep tier: synthesis over WDAPM results (model `deepseek-v4-flash`, configurable) |
| WDAPM | Metasearch gateway providing Tavily and Exa compatible endpoints for the deep tier |
| Chrome sidecar | Persistent browser with GUI (port 3001) for logging into platforms; CDP proxy on 9222 with Host-header rewrite so containers can attach |

## Quick Start

Requires Docker with Compose v2. Linux x86-64 only (Chrome sidecar).

```bash
git clone <this repo>
cd deepwsr

cp .env.example .env
# fill DEEPSEEK_API_KEY (https://platform.deepseek.com)
# optionally set DEEPWSR_TOKEN (required for any non-local deployment)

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
| `deepwsr_web_search` | `query`, `mode` (`fast` default / `deep`), `num_results` (1–100, deep tier cap, default 20). Returns answer + (deep) structured results with `[n]` markers |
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
| `WDAPM_URL` | `http://wdapm:8080` | WDAPM gateway (compose default) |
| `WDAPM_API_KEY` | — | WDAPM platform key |
| `CHROME_CDP_URL` | `http://chrome:9222` | Chrome CDP endpoint (compose default) |
| `CRAWL_TIMEOUT_SECONDS` | `30.0` | Per-page crawl timeout |
| `CRAWL_MAX_CONTENT_BYTES` | `5242880` | Markdown truncation cap |
| `DEEP_MAX_RESULTS` | `20` | Deep-tier result ceiling |

Compose ports are overridable: `DEEPWSR_PORT`, `WDAPM_PORT`, `CHROME_UI_PORT`, `CHROME_CDP_PORT`, `CHROME_CDP_RAW_PORT` (raw CDP on 9223 via the in-image `cdp-fwd` relay, for DevTools-style `ws://host:9223` debug connections).

## Development

Host needs `uv` (Python 3.12). Docker not required for tests:

```bash
uv sync
uv run pytest -q
uv run ruff check .
uv run mypy deepwsr/
```

## Security Notes

- `DEEPWSR_TOKEN` guards all endpoints; never deploy without one.
- The compose file maps the Chrome GUI (3001) and CDP (9222, 9223) to the host for login convenience. CDP is unauthenticated and grants full browser control, so on multi-user hosts bind them to localhost or drop the mapping and access Chrome only through the compose network.
- WDAPM's admin UI (18081) is unauthenticated until you set its admin password on first run — do this immediately.

## License

MIT — see [LICENSE](LICENSE).
