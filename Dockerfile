# syntax=docker/dockerfile:1

FROM node:22-slim AS ui
WORKDIR /src/frontend
RUN corepack enable
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM python:3.13-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /src/backend
COPY backend/pyproject.toml backend/README.md backend/uv.lock ./
COPY backend/src ./src
COPY --from=ui /src/frontend/dist ./src/agenthub/_ui

RUN uv pip install --system --no-cache . \
    && rm -rf /src

RUN useradd --create-home --uid 1000 agenthub \
    && mkdir -p /data \
    && chown -R agenthub:agenthub /data

USER agenthub
WORKDIR /data

ENV AGENTHUB_DATA_DIR=/data \
    AGENTHUB_HOST=0.0.0.0 \
    AGENTHUB_PORT=8787

EXPOSE 8787
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/health', timeout=2)"]

ENTRYPOINT ["agenthub"]
CMD ["serve"]
