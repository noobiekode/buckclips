# Self-hosting buckclips with Docker Compose

This tutorial runs the open-source buckclips web app on your own computer or server with Docker Compose. It is free (MIT) and needs no account. If you'd rather not run anything, the hosted buckclips Cloud is coming soon.

## What you are running

One container, `buckclips`, that holds everything: the web UI, the JSON API, the job queue and the clipping pipeline.

| Part | Where |
|---|---|
| Web app and API | http://localhost:8765 (API at `/api/v1`, interactive docs at `/docs`) |
| Projects, clips, Whisper models, caches | `./buckclips-data` next to `docker-compose.yml` |
| AI keys and settings | `.env` next to `docker-compose.yml` |

- The port is published on **127.0.0.1 only**. The app has no login, so anyone who can reach it can use it. Keep it that way unless you put it behind your own authentication (see the FAQ).
- The image includes FFmpeg with libass (captions), Node (yt-dlp's JavaScript runtime) and CPU transcription with faster-whisper. It is about 3 GB.

## Requirements

- Docker with Compose v2 (Docker Desktop on macOS and Windows, Docker Engine on Linux)
- Git
- About 10 GB of free disk for the image, the speech model and a few projects
- Optional: one AI key (Anthropic, Gemini, OpenAI, OpenRouter) or a local Ollama model, for ranking and titles
- Optional: a Groq key, for fast hosted transcription

The first build takes several minutes.

## Step 1: get the code

```bash
git clone https://github.com/noobiekode/buckclips && cd buckclips
cp .env.example .env
```

## Step 2: choose your AI and transcription providers

Open `.env`. Everything is optional; one AI key is enough to get good titles and ranking.

```bash
# The model that ranks clips and writes titles (Claude is the default)
ANTHROPIC_API_KEY=sk-ant-...

# Faster transcription: hosted Whisper on Groq, about $0.04 per hour of video
GROQ_API_KEY=gsk_...
BUCKCLIPS_TRANSCRIBE__BACKEND=api
```

Without the Groq lines, transcription runs on the CPU inside the container, at roughly real time on 8 cores.

You can also paste keys later in the app under **Settings → API keys**. Keys are removed from every log and output file. See [providers](providers.md) for other models and [configuration](configuration.md) for every setting.

## Step 3: build and start

```bash
docker compose up -d
docker compose logs -f            # Ctrl+C to stop following the logs
```

Open http://localhost:8765. The API docs are at http://localhost:8765/docs.

## Option: fully local AI with Ollama

To use no cloud AI at all, run [Ollama](https://ollama.com) on the host and point buckclips at it in `.env`:

```bash
OLLAMA_API_BASE=http://host.docker.internal:11434
BUCKCLIPS_MODELS__BULK=ollama_chat/llama3.1
BUCKCLIPS_MODELS__RANK=ollama_chat/llama3.1
BUCKCLIPS_MODELS__PACKAGE=ollama_chat/llama3.1
BUCKCLIPS_MODELS__VISION=ollama_chat/llava
```

- **Docker Desktop (macOS, Windows):** `host.docker.internal` works as is.
- **Docker Engine on Linux:** add `extra_hosts: ["host.docker.internal:host-gateway"]` to the service, and start Ollama with `OLLAMA_HOST=0.0.0.0` so the container can reach it. Don't expose port 11434 to your network; block it with your firewall.

Then `docker compose up -d` again. Local models are slower and pick clips less well than the hosted ones, but they cost nothing.

## Verify the install

```bash
docker compose ps                                  # the buckclips service is "running"
curl -s http://localhost:8765/api/v1/health        # {"ok": true, "version": ..., "features": ...}
docker compose exec buckclips buckclips doctor     # every check green, or a fix for each
```

Then do one real run: in the app, paste a short video you have the rights to (10–20 minutes), keep the defaults and generate. You should see each step's progress and, at the end, clips sorted by score that play on hover. If a run fails, the job shows the error and a fix; see [troubleshooting](troubleshooting.md).

## Live clipping from OBS

To record from OBS, publish the RTMP port too. Under `ports` in `docker-compose.yml`, add:

```yaml
      - "127.0.0.1:1935:1935"
```

Point OBS at `rtmp://127.0.0.1:1935/live`. See [live streams](live.md).

## Updating

```bash
git pull
docker compose up -d --build
```

Your projects and settings in `./buckclips-data` and `.env` are kept. Read `CHANGELOG.md` for anything that changed.

## Backups

Everything you'd want to keep is in two places: `./buckclips-data` (projects, clips, the job history and Autopilot watches) and `.env`. Stop the app, copy both, start it again:

```bash
docker compose stop
tar czf buckclips-backup-$(date +%F).tgz buckclips-data .env
docker compose start
```

`buckclips-data/cache` and the Whisper models can be left out; they are downloaded again.

## Frequently asked questions

### Does self-hosting cost anything?

The software is free and MIT-licensed. You pay only your AI provider for what you use, typically a few cents per stream, and the cost cap stops a run before it goes over ($1.00 by default).

### Can I run it without any cloud AI?

Yes. Use Ollama as above, and keep transcription local (the default). Or run with no AI at all: clips are still found from audio, video and chat signals, with simpler titles.

### Do I need a GPU?

No. Docker runs on the CPU. For speed, use hosted transcription (Groq) or the local Mac install, which uses Apple Silicon.

### Is Apple Silicon supported?

Yes. Docker works, but the [local install](setup.md#option-b-local-install-on-macos-apple-silicon-recommended) is faster on a Mac: transcription uses mlx-whisper and encoding uses VideoToolbox, which a container can't reach.

### Can other people on my network use it?

The open-source app is single-user and has no login. You can let it answer to another host name with `--allow-host`, but anyone who can reach it can use it, so only do that on a network you trust, or behind a reverse proxy with its own authentication. Accounts, teams and hosting for many users are what buckclips Cloud adds.

### Where is my content stored?

Only on your machine, in `./buckclips-data`. Nothing is uploaded anywhere except the text and frames sent to the AI provider you chose.
