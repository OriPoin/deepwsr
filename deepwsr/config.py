from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """deepwsr settings. Loaded from env / .env (no prefix; see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # DeepSeek (fast tier server-side web_search + deep tier synthesis)
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-v4-flash"
    deepseek_timeout_seconds: float = 60.0

    # WDAPM (deep tier structured results: Tavily + Exa)
    wdapm_url: str = ""
    wdapm_api_key: str = ""
    wdapm_timeout_seconds: float = 15.0

    # Browser / CDP (crawl4ai)
    chrome_cdp_url: str = ""
    crawl_timeout_seconds: float = 30.0
    crawl_max_content_bytes: int = 5 * 1024 * 1024

    # Results
    deep_max_results: int = 20

    # API auth: when set, every endpoint requires `Authorization: Bearer <token>`.
    # Empty disables auth (local development).
    deepwsr_token: str = ""
    # MCP transport security (DNS rebinding protection): comma-separated extra
    # Host header values and Origin header values to allow (e.g. a public
    # reverse-proxy hostname). Defaults cover localhost and the Compose service name.
    mcp_allowed_hosts: str = ""
    mcp_allowed_origins: str = ""
