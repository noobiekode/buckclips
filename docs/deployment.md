# Deployment

> Local Mac and Linux setups are documented with v0.1. Docker and NVIDIA setups come in Phase B.

## Local macOS (Apple Silicon), recommended

```bash
brew install uv ffmpeg-full deno
```

- **`ffmpeg-full`** includes libass for captions. Homebrew's plain `ffmpeg` does not ([ADR 0019](decisions/0019-ffmpeg-build-requirements.md)).
- **`deno`** is the JavaScript runtime yt-dlp needs for full YouTube support.

## Local Linux

Install `ffmpeg` (with libass; most distro builds include it) and `uv`. For NVIDIA GPUs, use `--extra cuda`.

## The web app (`buckclips serve`)

```bash
uv run buckclips serve        # http://127.0.0.1:8765
```

From a git clone it builds `web/` the first time (needs Node.js and pnpm). Release wheels include the built UI. The server listens on 127.0.0.1 only and has no login; see [server/README.md](https://github.com/noobiekode/buckclips/blob/main/server/README.md#security).

## Docker

```bash
docker compose up             # builds the image the first time; then open http://localhost:8765
```

- The image has FFmpeg with libass, Node (yt-dlp's JavaScript runtime) and CPU transcription (faster-whisper). It's about 3 GB.
- Projects, Whisper models and caches live in `./buckclips-data`.
- AI keys come from `.env` next to `docker-compose.yml`.
- Transcription runs on the CPU, in int8 and without temperature retries (`transcribe.faster_whisper_compute_type = "auto"`, `transcribe.retries = "auto"`): 3 minutes of game audio take about 2 minutes on 4 cores of an M1 Pro. With `GROQ_API_KEY` and `BUCKCLIPS_TRANSCRIBE__BACKEND=api` in `.env`, an hour of video costs about $0.04 and takes a minute or two.
- The web app can't save API keys here (there is no system keychain in a container). Put them in `.env` next to `docker-compose.yml` and run `docker compose up -d` again.
- The port is published on 127.0.0.1 only, because the app has no login. Don't change that to `0.0.0.0` on a shared network.
- Live clipping from OBS needs the RTMP port too: add `- "127.0.0.1:1935:1935"` under `ports` and point OBS at `rtmp://127.0.0.1:1935/live`.

## Hosting it for other people

The open-source app is single-user by design (ADR 0029). Hosting for many users (accounts, quotas, a database, workers) is the separate buckclips Cloud edition.
