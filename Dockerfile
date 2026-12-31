FROM ghcr.io/astral-sh/uv:0.9.18 AS uv
FROM python:3.12.12-slim AS builder
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
COPY LICENSE ./
RUN uv sync --locked --no-dev
FROM python:3.12.12-slim
RUN groupadd -g 10001 homemon && useradd -u 10001 -g homemon -M homemon \
    && install -d -o homemon -g homemon -m 0700 /var/lib/homemon
WORKDIR /app
COPY --from=builder /app /app
COPY migrations ./migrations
COPY alembic.ini ./
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"]
CMD ["uvicorn", "homemon.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "15", "--no-access-log", "--log-config", "logging.json"]
COPY logging.json ./
