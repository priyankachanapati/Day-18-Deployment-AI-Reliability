# syntax=docker/dockerfile:1.7
# Production image for the policy assistant API. No secrets are baked in: all configuration arrives as environment
# variables at run time (docker run --env-file / compose env_file). Build: docker build -t production-ai-service:1.0.0 .

# ---------- build stage: resolve the locked environment with uv ----------
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
# exact versions from uv.lock, no dev tools (pytest/ruff) in the image
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

# ---------- runtime stage ----------
FROM python:3.12-slim AS runtime
LABEL org.opencontainers.image.title="production-ai-service" org.opencontainers.image.version="1.0.0"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/app/.venv/bin:$PATH APP_ENV=production HOME=/home/app
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY vendor ./vendor
COPY app ./app
USER app
# Pre-download the public all-MiniLM-L6-v2 ONNX embedding model (no secrets) so start-up needs no network access.
RUN python -c "from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2 as E; E()(['warm-up'])"
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=60s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"
# One worker: the rate limiter and circuit breakers are in-process (see RUNBOOK.md for scaling out).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--timeout-graceful-shutdown", "20", "--no-server-header"]
