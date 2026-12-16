# buckclips

**An open-source AI clipper for gaming streams and VODs.** Paste a Twitch, YouTube or Kick link, or a local file. buckclips finds the best moments and exports:

- **Shorts** (15–90 s, 9:16) for TikTok, Reels and YouTube Shorts, with your facecam stacked over the gameplay and burned-in captions.
- **Long cuts** (5–10 min, 16:9): a whole match, round, boss fight or story arc, with clean starts and ends.

Each clip comes with a title, caption, hashtags and a thumbnail. Everything runs on your own machine using your own API keys. It runs well on Apple Silicon Macs, and no NVIDIA GPU is needed.

> **Status: v0.1 release candidate.** Finding, cutting, captioning and packaging clips from VODs, local files and live streams works end to end, from the CLI or the local web app. A desktop app is next; see the [plan](docs/PLAN.md).

<!-- TODO(v0.1): demo GIF -->

## Ways to use buckclips

| Option | Details |
|---|---|
| **Hosted web app** | buckclips Cloud, coming soon: no setup, no GPU, no keys to manage <!-- TODO(launch): add the buckclips Cloud link --> |
| **Self-host** | `docker compose up` (below), or the step-by-step [self-hosting tutorial](docs/self-hosting.md). Free and open source (MIT), on your own computer or server |
| **Command line** | `buckclips run <link>`: the whole pipeline in one command, scriptable, see the [CLI quickstart](#quickstart-the-command-line) |
| **MCP server** | `buckclips mcp`: make and edit clips from Claude Code, Cursor and other MCP clients, see [the API guide](docs/api.md#mcp-server) |
| **REST API** | The local app's JSON API at `/api/v1`, with interactive docs at `/docs` while it runs, see the [API reference](docs/api.md) |

## Why buckclips?

Most AI clippers pick moments by reading the transcript. In gaming, the best moments are often a clutch play, a scream or chat exploding in `KEKW`, with few words spoken. buckclips scores every second of the stream from **multiple signals**:

- audio loudness and screams
- chat message velocity and emotes (when chat is available)
- motion and scene changes
- what the streamer says (transcript cues)
- crowd signals such as Twitch viewer clips and YouTube "most replayed"

An LLM then ranks the best candidates and reviews their frames. Every clip records **why** it was chosen. See [docs/highlight-detection.md](docs/highlight-detection.md).

## Quickstart: the web app

```bash
# macOS (ffmpeg-full, not ffmpeg: Homebrew's plain ffmpeg can't burn in captions)
brew install uv ffmpeg-full deno node pnpm
git clone https://github.com/noobiekode/buckclips && cd buckclips
cp .env.example .env              # optional: add one AI key, e.g. ANTHROPIC_API_KEY
uv sync
uv run buckclips serve            # builds the web UI the first time, then opens it
```

Or with Docker, on any OS:

```bash
docker compose up                 # then open http://localhost:8765
```

In the app you paste a link (or drop a video), pick clip length, game type and caption style, and watch every step run. Clips come sorted by score. Each one plays on hover and has copy buttons for the title and post text, plus downloads. The editor trims a clip by clicking words in its transcript, changes its text, caption style and layout, and re-renders just that clip. The **Live** page records a stream while you play, with a "Clip that!" button.

### Use it from an AI agent (MCP)

`buckclips mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server. Agents like Claude Code or Cursor can make clips ("clip the best moments of this stream"), read the results, and trim or retitle clips:

```bash
claude mcp add buckclips -- uv run --directory "$PWD" buckclips mcp
```

Jobs an agent starts show up in the web app too.

## Quickstart: the command line

```bash
# macOS (ffmpeg-full, not ffmpeg: Homebrew's plain ffmpeg can't burn in captions)
brew install uv ffmpeg-full deno
git clone https://github.com/noobiekode/buckclips && cd buckclips
cp .env.example .env              # then add one AI key, e.g. ANTHROPIC_API_KEY (any provider works)
uv sync                           # installs everything (mlx-whisper on Apple Silicon), ~5 min
uv run buckclips doctor           # checks ffmpeg, captions, encoder, keys; tells you any fix
uv run buckclips run "https://www.youtube.com/watch?v=..."
uv run buckclips gallery buckclips-projects/<project> --serve --open   # watch the clips
```

What to expect on the first run:

- The speech model (Whisper, ~1.6 GB) downloads once. buckclips says so; on a slow connection it can take several minutes.
- Transcription runs locally at about 4× real time on an M1 Pro: a 2-hour stream takes about 30 minutes. Later runs of the same stream reuse it.
- Before any AI spending, you see an estimate (typically a few cents per stream) and the cap ($1.00 by default).
- No key? Clips are still found and cut from the audio, video and chat signals, with simpler titles.

> **macOS and captions:** Homebrew's `ffmpeg` is built without libass, so captions can't be burned in. Install `ffmpeg-full` as above; it sits next to `ffmpeg` and buckclips finds it automatically. `buckclips doctor` tells you if this is missing. See [troubleshooting](docs/troubleshooting.md#captions-are-missing--ffmpeg-has-no-libass).

Useful flags for `buckclips run`:

| Flag | What it does |
|---|---|
| `--yes` | Don't ask before LLM spending. Without a terminal it never asks anyway. |
| `--max-cost 2.50` | LLM spend cap for this run in USD (default $1.00 from config; `0` = no cap). |
| `--max-height 720` | Highest resolution downloaded and rendered (default 1080). |
| `--facecam 0.75,0,0.25,0.3` | Set the facecam rectangle (fractions or pixels); `none` disables facecam layouts. Normally detected for you. |
| `--language hi` | Spoken language (default: detected). Use `hi` for Hindi/Hinglish streams. |

Clips land in `buckclips-projects/<project>/clips/<id>/`: `video.mp4`, `thumbnail.jpg` and `metadata.json` (title, description, hashtags). To watch them all in your browser, with copy buttons for each post's text:

```bash
uv run buckclips gallery buckclips-projects/<project> --serve --open
```
 Each clip is described by an edit plan in `plans/<id>.json`. Edit one (trim the times, move the crop) and re-render just the changed clips:

```bash
uv run buckclips render buckclips-projects/<project>
```

## Features

- **YouTube, Twitch, Kick and uploads.** Paste a YouTube video, a Twitch VOD or clip, or a Kick VOD or clip (yt-dlp, 1000+ sites), or use your own file. Long VODs use a staged download, so only the parts that are needed are fetched at full quality.
- **Live clipping.** Record a YouTube or Twitch stream while it is live, or from OBS. Clips appear during the stream, a "Clip that!" button marks a moment, and you get a best-of at the end. See [docs/live.md](docs/live.md).
- **Autopilot.** Add a YouTube channel, Twitch channel or playlist, and buckclips clips every new video it posts with the settings you chose, while `buckclips serve` runs.
- **Multi-signal highlight detection.** Every second is scored from audio loudness and screams, chat velocity and emotes, motion and scene changes, transcript cues, and crowd signals such as Twitch viewer clips and YouTube "most replayed". Genre presets (FPS, MOBA, horror, just chatting) tune the weights.
- **AI clip ranking.** Any LLM through LiteLLM (Claude, Gemini, GPT, OpenRouter or a local Ollama model) ranks the candidates, and a vision model checks their frames and rejects menus, lobbies and BRB screens. No key? Clips are still found from the signals.
- **Scores you can read.** Every clip gets a score and a record of **why** it was chosen, so you can see which signals fired.
- **Smart 9:16 layouts.** Your facecam stacked over the gameplay (detected automatically), gameplay with a facecam inset, or a crop that follows the action.
- **Word-synced captions.** Local Whisper transcription (mlx-whisper on Apple Silicon, faster-whisper on CUDA or CPU) or a hosted API, with the active word highlighted, four styles, and Latin and Devanagari scripts (Hindi and Hinglish).
- **Hook titles.** An AI-written headline burned into the top of each short for its opening seconds.
- **Ready to post.** A title, description, hashtags and thumbnail for every clip, in `clips/<id>/metadata.json`, with copy buttons in the app.
- **Shorts and long cuts.** 15–90 s vertical shorts and 5–10 min 16:9 cuts of a whole match, round or boss fight.
- **Cost control.** A cost estimate before any AI spending and a cap per run ($1.00 by default). Typical spend is a few cents per stream.
- **Your keys stay yours.** Add keys in **Settings → API keys** (saved in your system keychain, never a file) or as environment variables. They are removed from every log and output file.
- **Fast on a laptop.** Hardware encoding with VideoToolbox, NVENC or x264. Runs well on Apple Silicon; no NVIDIA GPU needed.
- **Real-time progress.** Every pipeline step streams to the browser while your video processes.
- **Edit plans.** Every clip is a JSON edit plan. Tweak it and re-render without running detection again.

## Your responsibility

**Only clip content you own or have permission to use.** Respect the platforms' terms of service and the creators whose streams you process. buckclips is a tool, and you are responsible for how you use it and what you publish.

## Documentation

Everything beyond this page lives in [`docs/`](docs/):

| Guide | What it covers |
|---|---|
| [Setup](docs/setup.md) | Docker-first install, local install on macOS and Linux, first-run checklist |
| [Self-hosting tutorial](docs/self-hosting.md) | Step by step with Docker Compose: keys, verifying, updating, backups, FAQ |
| [Configuration](docs/configuration.md) | Every setting and environment variable |
| [App guide](docs/app-guide.md) | The web app's screens and workflows, and open source vs hosted |
| [Architecture](docs/architecture.md) | How the CLI, web app, job server and pipeline fit together |
| [Pipeline stages and artifacts](docs/pipeline.md) | What each stage reads and writes |
| [API reference](docs/api.md) | The local REST API, server-sent events and the MCP server |
| [Development](docs/development.md) | Running from source, tests, the web UI, contributing workflow |
| [Troubleshooting](docs/troubleshooting.md) | Fixes for the common ways things go wrong |

Topic guides: [highlight detection](docs/highlight-detection.md), [live streams](docs/live.md), [captions](docs/captions.md), [layouts and the facecam](docs/layouts.md), [AI and transcription providers](docs/providers.md), [extending buckclips](docs/extending.md), [deployment notes](docs/deployment.md), [release checklist](docs/release-checklist.md) and the [architecture decisions](docs/decisions/).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). AI coding agents should read [AGENTS.md](AGENTS.md).

## License

MIT; see [LICENSE](LICENSE). Third-party licences are listed in [NOTICE](NOTICE).
