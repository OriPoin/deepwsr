FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

WORKDIR /workspace

COPY pyproject.toml uv.lock ./
COPY deepwsr/ deepwsr/
RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runtime

WORKDIR /workspace

COPY --from=builder /workspace/.venv /workspace/.venv
COPY deepwsr/ deepwsr/

ENV PATH="/workspace/.venv/bin:$PATH"

EXPOSE 8080

# No local browser: crawling attaches to the shared Chrome sidecar via CDP
# (CHROME_CDP_URL). Without CDP configured, /v1/read needs crawl4ai's own
# browser, which this image deliberately does not bundle.
CMD ["uvicorn", "deepwsr.main:app", "--host", "0.0.0.0", "--port", "8080"]
