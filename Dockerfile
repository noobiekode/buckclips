# buckclips: the open-source app in one container (web UI + engine + CLI).
#
#   docker compose up            # then open http://localhost:8765
#
# Transcription runs on the CPU with faster-whisper here. For speed, set
# BUCKCLIPS_TRANSCRIBE__BACKEND=api and a GROQ_API_KEY in .env (cents per hour).

FROM node:22-slim AS web
WORKDIR /web
RUN corepack enable
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never
# ffmpeg (Debian's build has libass for captions), fonts for libass, and Node as the
# JavaScript runtime yt-dlp needs for YouTube.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fontconfig nodejs ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY core/ core/
COPY cli/ cli/
COPY server/ server/
COPY --from=web /web/out server/buckclips_server/static
RUN uv sync --locked --no-dev --extra cpu
ENV PATH=/app/.venv/bin:$PATH \
    BUCKCLIPS_PATHS__WORKSPACE_ROOT=/data/projects \
    BUCKCLIPS_PATHS__CACHE_DIR=/data/cache \
    HF_HOME=/data/models
# Readable by the app user whatever permissions the files had on the build machine.
RUN chmod -R a+rX /app \
    && useradd --create-home --uid 1000 buckclips && mkdir -p /data && chown buckclips /data
USER buckclips
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/v1/health')"
CMD ["buckclips", "serve", "--host", "0.0.0.0", "--no-open"]
