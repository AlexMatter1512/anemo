# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.12.9 AS uv

FROM python:3.12-slim-trixie AS base
WORKDIR /app/workers
ENV UV_LINK_MODE=copy
COPY workers/pyproject.toml workers/uv.lock ./
COPY domain/ /app/domain/
RUN useradd --uid 10001 --user-group --create-home anemo
ENTRYPOINT ["/app/workers/.venv/bin/python", "-B", "/app/workers/worker.py"]

FROM base AS control
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-python-downloads
COPY workers/ ./
USER anemo
CMD ["control"]

FROM base AS opencv
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0t64 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

FROM opencv AS cpu
# Debian trixie's FFmpeg 7.1 drops the final frame when normalizing some clips.
COPY --from=mwader/static-ffmpeg:9.0.1@sha256:54e55b0cb8f672870fc38ceb2e6c411855cb3b39c505f5f3b2505ee01ed5f2b7 /ffmpeg /ffprobe /usr/local/bin/
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-python-downloads --extra cpu
COPY workers/ ./
USER anemo
CMD ["cpu"]

FROM opencv AS ml
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl git \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o anemo -g anemo /model-cache
ENV XDG_CACHE_HOME=/model-cache \
    HF_HOME=/model-cache/huggingface
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-python-downloads --extra ml
COPY workers/ ./
USER anemo
CMD ["ml"]
