# buckclips

**An open-source AI clipper for gaming streams and VODs.** Paste a Twitch, YouTube or Kick link, or a local file. buckclips finds the best moments and exports:

- **Shorts** (15–90 s, 9:16) for TikTok, Reels and YouTube Shorts, with your facecam stacked over the gameplay and burned-in captions.
- **Long cuts** (5–10 min, 16:9): a whole match, round, boss fight or story arc, with clean starts and ends.

Each clip comes with a title, caption, hashtags and a thumbnail. Everything runs on your own machine using your own API keys. It runs well on Apple Silicon Macs, and no NVIDIA GPU is needed.

> **Status: v0.1 release candidate.** Finding, cutting, captioning and packaging clips from VODs, local files and live streams works end to end, from the CLI or the local web app. A desktop app is next; see the [plan](docs/PLAN.md).

<!-- TODO(v0.1): demo GIF -->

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

## Features (v0.1 target)

- Download with yt-dlp (YouTube, Twitch, Kick and 1000+ sites), or use local files. Long VODs use a staged download, so only the needed parts are fetched at full quality.
- Chat replay: YouTube via yt-dlp, any platform via chat-file import, and experimental Twitch/Kick fetchers.
- Local transcription: mlx-whisper (Apple Silicon), faster-whisper (CUDA/CPU), or hosted APIs.
- Multi-signal highlight scoring with configurable weights and genre presets.
- Any LLM via LiteLLM; Claude by default. Per-run cost estimate and cost cap. Add keys in **Settings → API keys** (saved in your system keychain, never a file) or as environment variables; they are redacted from every log and output file. Claude and Gemini work out of the box: pick one in **Settings → AI models**.
- 9:16 layouts: facecam stacked over gameplay (default when there's a cam), gameplay with a facecam inset, or a crop that follows the action. Automatic facecam detection with a debug picture and manual override.
- Hardware encoding: VideoToolbox, NVENC, or x264.
- Word-by-word captions with highlighted active word, four styles, Latin and Devanagari (Hindi/Hinglish).
- A title, description, hashtags and thumbnail for every clip, ready to post (`clips/<id>/metadata.json`).
- Every clip is a JSON edit plan. Tweak it and re-render without re-running detection.

## Your responsibility

**Only clip content you own or have permission to use.** Respect the platforms' terms of service and the creators whose streams you process. buckclips is a tool, and you are responsible for how you use it and what you publish.

## Documentation

- [Architecture](docs/architecture.md)
- [Pipeline stages and artifacts](docs/pipeline.md)
- [Configuration](docs/configuration.md)
- [Captions](docs/captions.md)
- [Layouts and the facecam](docs/layouts.md)
- [Live streams](docs/live.md): record YouTube/Twitch (or OBS) live with chat, clips during the stream, "clip that!", best-of at the end
- [AI and transcription providers](docs/providers.md)
- [Highlight detection](docs/highlight-detection.md)
- [Extending buckclips](docs/extending.md)
- [The web app and its API](server/README.md)
- [Deployment and Docker](docs/deployment.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Release checklist](docs/release-checklist.md)
- [Architecture decisions](docs/decisions/)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). AI coding agents should read [AGENTS.md](AGENTS.md).

## License

MIT; see [LICENSE](LICENSE). Third-party licences are listed in [NOTICE](NOTICE).
