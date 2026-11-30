# syntax=docker/dockerfile:1
FROM node:22-trixie-slim AS web-build
COPY --from=oven/bun:1.4.0 /usr/local/bin/bun /usr/local/bin/bun
WORKDIR /app/web
COPY web/ ./
RUN --mount=type=cache,target=/root/.bun/install/cache bun install --frozen-lockfile
RUN bun run build

FROM python:3.12-slim-trixie
WORKDIR /app/studio
COPY studio/pyproject.toml studio/uv.lock ./
COPY domain/ /app/domain/
RUN --mount=from=ghcr.io/astral-sh/uv:0.12.9,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_LINK_MODE=copy uv sync --locked --no-dev --no-python-downloads
COPY studio/ ./
COPY --from=web-build /app/web/build /app/web/build

USER 10001:10001
EXPOSE 8001
CMD [".venv/bin/python", "-B", "-m", "uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8001"]
