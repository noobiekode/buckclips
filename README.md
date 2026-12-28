# buckclips: open-source AI clipping for streams, podcasts and long videos

**Free, open-source AI clipper: turn gaming streams, podcasts, interviews and any long video into TikTok, YouTube Shorts and Instagram Reels clips. A self-hosted OpusClip alternative, built first for streamers.**

| | buckclips | Opus Clip | Klap | Vizard |
|---|---|---|---|---|
| Open source | Yes | No | No | No |
| Self-hostable | Yes (Docker or local) | No | No | No |
| Free without watermark | Yes | No | No | — |
| Clips live streams while they run | Yes | — | — | — |
| MCP server for AI agents | Yes | Pro plan ($29/mo) | — | — |
| Free local AI (Ollama, LM Studio) | Yes | No | No | No |

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](docs/self-hosting.md)
[![GitHub stars](https://img.shields.io/github/stars/noobiekode/buckclips?style=social)](https://github.com/noobiekode/buckclips)
[![Last commit](https://img.shields.io/github/last-commit/noobiekode/buckclips)](https://github.com/noobiekode/buckclips/commits/main)

**An open-source AI clipper for streams, podcasts and long videos.** Paste a Twitch, YouTube or Kick link, or a local file. buckclips finds the best moments and exports:

- **Shorts** (15–90 s, 9:16) for TikTok, Reels and YouTube Shorts, with your facecam stacked over the gameplay and burned-in captions.
- **Long cuts** (5–10 min, 16:9): a whole match, round or boss fight, or a full podcast segment, with clean starts and ends.

Each clip comes with a title, caption, hashtags and a thumbnail. Everything runs on your own machine, with your own AI key, a free model on your computer, or no AI at all. It runs on macOS, Windows and Linux (all three tested in CI), and well on Apple Silicon; no NVIDIA GPU is needed.

> **Status: v0.1.** Finding, cutting, captioning and packaging clips from VODs, local files and live streams works end to end, from the CLI or the local web app, on macOS, Windows and Linux.

<!-- TODO(v0.1): demo GIF -->

## Install

**Let your coding agent do it.** Paste this into Claude Code, Cursor or any coding agent:

```text
Install buckclips (https://github.com/noobiekode/buckclips) on this computer.
Follow docs/setup.md for my operating system, then run `uv run buckclips doctor`
and fix anything it reports. Start the web app with `uv run buckclips serve` and
tell me the address. Don't add any API keys; I'll do that in Settings.
```

**Or by hand**, one line for the tools, then the same three steps everywhere:

| OS | Tools |
|---|---|
| macOS | `brew install uv ffmpeg-full deno node pnpm` |
| Ubuntu / Debian | `sudo apt install -y git ffmpeg nodejs npm && curl -LsSf https://astral.sh/uv/install.sh \| sh && npm i -g pnpm` |
| Windows | `winget install astral-sh.uv Gyan.FFmpeg DenoLand.Deno OpenJS.NodeJS Git.Git` then `npm i -g pnpm` |

```bash
git clone https://github.com/noobiekode/buckclips && cd buckclips
uv sync                    # ~5 min the first time
uv run buckclips serve     # opens the web app; `uv run buckclips doctor` checks your setup
```

Or `docker compose up` on any OS, then open http://localhost:8765. Details per OS, GPU support and the first-run checklist: [docs/setup.md](docs/setup.md).

## Ways to use buckclips

| Option | Details |
|---|---|
| **Hosted web app** | buckclips Cloud, coming soon: no setup, no GPU, no keys to manage <!-- TODO(launch): add the buckclips Cloud link --> |
| **Self-host** | `docker compose up` (below), or the step-by-step [self-hosting tutorial](docs/self-hosting.md). Free and open source (MIT), on your own computer or server |
| **Command line** | `buckclips run <link>`: the whole pipeline in one command, scriptable, see the [CLI quickstart](#quickstart-the-command-line) |
| **MCP server** | `buckclips mcp`: make and edit clips from Claude Code, Cursor and other MCP clients, see [the API guide](docs/api.md#mcp-server) |
| **REST API** | The local app's JSON API at `/api/v1`, with interactive docs at `/docs` while it runs, see the [API reference](docs/api.md) |

## Why buckclips?

Most AI clippers pick moments by reading the transcript alone. That works for talk, but in gaming the best moments are often a clutch play, a scream or chat exploding in `KEKW`, with few words spoken. buckclips scores every second of the video from **multiple signals**, so it finds both:

- audio loudness and screams
- chat message velocity and emotes (when chat is available)
- motion and scene changes
- what is said (transcript cues): the story, the punchline, the hot take
- crowd signals such as Twitch viewer clips and YouTube "most replayed"

An LLM then ranks the best candidates and reviews their frames. On a podcast or interview, where the words carry the moment, the transcript and the LLM do most of the work; on a stream, the audio, chat and motion signals catch what words miss. Every clip records **why** it was chosen. See [docs/highlight-detection.md](docs/highlight-detection.md).

## Who is this for?

- **Streamers**: turn every VOD into shorts and long cuts, clip while you're still live, or let Autopilot clip every new stream.
- **Clip editors and channel managers**: get ranked candidates with the reason each was picked, then fix times, text and layout and re-render just that clip.
- **Gaming YouTubers**: long cuts of whole matches, rounds and boss fights, plus shorts from the same video.
- **Podcasters and interview shows**: shorts of the best stories, answers and hot takes from each episode, with calm podcast-style captions.
- **Anyone with long videos**: talks, lectures, vlogs and webinars, cut into shorts you can post.
- **Hindi and Hinglish creators**: captions in Devanagari or romanized Hinglish, and language detection that isn't fooled by English game audio.
- **Developers and AI-agent users**: a Python library, a CLI, a local REST API and an MCP server, all MIT.

## Self-hosted or hosted

Two ways to run it, same engine either way:

| | Self-hosted (this repo) | buckclips Cloud (coming soon) |
|---|---|---|
| **Price** | Free | Plans to be announced |
| **Speed** | Transcription at about 4× real time on an M1 Pro (a 2-hour stream takes about 30 min); faster with hosted transcription | Runs on our servers; nothing runs on your computer |
| **AI keys** | Bring your own: Claude, Gemini, OpenAI, OpenRouter, Groq or a local Ollama model | Included, nothing to set up |
| **Watermark / limits** | None, ever. No caps on videos or minutes | To be announced |
| **Live clipping** | Included | Included |
| **Autopilot** | Included, while `buckclips serve` is running | Around the clock on cloud workers |
| **Posting** | Download clips and post them yourself | Post and schedule to YouTube, TikTok and Instagram |
| **Setup** | Docker, or `uv` with FFmpeg; Whisper model downloads once | Sign in and paste a link |
| **MCP / API for agents** | Local MCP server and API, only while your computer is on | Always-on hosted endpoint with API keys |
| **Your data** | Your computer | Our servers |

## Compared to Opus Clip, Klap and Vizard

From their public pricing pages, checked December 2026. Prices change; check their pages before you decide.

| | Free plan | Paid from | Open source |
|---|---|---|---|
| **buckclips** | Self-hosted: free, no watermark, no cap. You pay only your own AI usage, usually a few cents per stream | buckclips Cloud: coming soon | Yes |
| **Opus Clip** | 60 credits/mo, watermark on animated captions, 9:16 only, exports and storage expire after 3 days | $15/mo (Starter), $29/mo (Pro) | No |
| **Klap** | One video to try; downloading needs a paid plan | $14.50/mo billed yearly, $29 monthly (100 clips), billed per clip | No |
| **Vizard** | 60 credits/mo (1 credit per minute uploaded), 720p exports | Creator plan, billed in credits per minute uploaded | No |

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

### Automate it: MCP server and REST API

You don't need the web app: the whole pipeline is callable by AI agents and scripts.

**MCP server.** `buckclips mcp` is a built-in [Model Context Protocol](https://modelcontextprotocol.io) server, so Claude Code, Claude Desktop, Cursor or any local MCP client can clip and edit videos for you. It runs on your computer with your own keys, and jobs it starts show up in the web app too.

```bash
# Claude Code (run inside the buckclips folder)
claude mcp add buckclips -- uv run --directory "$PWD" buckclips mcp
```

For Claude Desktop and Cursor, add this server entry (Claude Desktop: Settings → Developer → Edit Config; Cursor: `~/.cursor/mcp.json`). Use the full path to `uv` if the app can't find it, e.g. `/opt/homebrew/bin/uv`:

```json
{
  "mcpServers": {
    "buckclips": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/buckclips", "buckclips", "mcp"]
    }
  }
}
```

Tools: `make_clips` (a URL or a local file; `clip_length`, `preset` for the game type, `long_cuts`, `language`, `caption_style`; waits and reports progress, or `wait: false` to return at once), `list_projects`, `get_clips` (files, titles, post text, scores and why each was picked), `edit_clip` (new start and end, title, caption, hashtags or caption style, then re-render), `export_clip` (copy a clip's files to a folder), `check_setup`, `list_caption_styles`, `job_status`, `cancel_job` and `delete_project`. The easiest setup is **Settings → AI agents (MCP)** in the app: it shows the command and config for this computer with copy buttons. `buckclips serve --mcp` also serves MCP over HTTP at `/mcp`. A prompt like *"clip the best moments of this stream and make the second clip start 3 seconds earlier"* is a one-liner in your agent.

claude.ai and ChatGPT can only reach a server on the internet; a hosted MCP URL with sign-in comes with buckclips Cloud.

**REST API.** n8n, scripts and curl use the local JSON API at `http://127.0.0.1:8765/api/v1` (interactive docs at `/docs`): start a run, follow it with server-sent events, read the clips.

```bash
curl -s -X POST http://127.0.0.1:8765/api/v1/runs -H 'content-type: application/json' \
  -d '{"source": "https://www.youtube.com/watch?v=...", "clip_length": "short"}'
```

Step-by-step setup for every client and the full endpoint list are in the [API guide](docs/api.md).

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
| `--from 1:20:00 --to 2:05:00` | Only clip that part of the video. Only it is transcribed and analysed, so it's faster and the AI costs less. |
| `--find "when I clutch the 1v4"` | Look for a moment you describe; clips that show it come first. |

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
- **Autopilot.** Add a YouTube channel, Twitch channel or playlist, and buckclips clips every new video it posts with the settings you chose, while `buckclips serve` runs. Turn on "Record live streams too" and it starts a live clipping session by itself when the channel goes live.
- **Alerts.** A Discord or Telegram message, or a signed webhook for n8n, Zapier or your own script, when clips are ready, a run fails or a live session ends (Settings → Alerts, [docs/alerts.md](docs/alerts.md)).
- **Free local AI.** Pick and title clips with Ollama, LM Studio or any OpenAI-compatible server on your own computer: no key, no cost, nothing leaves your machine. Settings → Free local AI finds your models and tests them.
- **Multi-signal highlight detection.** Every second is scored from audio loudness and screams, chat velocity and emotes, motion and scene changes, transcript cues, and crowd signals such as Twitch viewer clips and YouTube "most replayed". Genre presets (FPS, MOBA, horror, just chatting) tune the weights; just chatting suits podcasts and talk.
- **AI clip ranking.** Any LLM through LiteLLM (Claude, Gemini, GPT, OpenRouter or a local Ollama model) ranks the candidates, and a vision model checks their frames and rejects menus, lobbies and BRB screens. No key? Clips are still found from the signals.
- **Clip just part of a stream.** Give a start and end (1:20:00 to 2:05:00), and only that part is transcribed and analysed: a 45-minute part of a 6-hour stream costs what a 45-minute video does.
- **Find a moment you describe.** Type what you're looking for, like "when I clutch the 1v4" or "the part about Lord Byron", and clips that show it come first. It works from the words that are said even without an AI key, and with AI it also finds moments described in other words.
- **Scores you can read.** Every clip gets a score and a record of **why** it was chosen, so you can see which signals fired.
- **Smart 9:16 layouts.** Your facecam stacked over the gameplay (detected automatically), gameplay with a facecam inset, a crop that follows the action, or for podcasts one that follows whoever is talking, or both people in two bands.
- **Word-synced captions.** Local Whisper transcription (mlx-whisper on Apple Silicon, faster-whisper on CUDA or CPU) or a hosted API, with the active word highlighted, a gallery of eleven styles (boxed word, neon, highlighter and more), and Latin and Devanagari scripts (Hindi and Hinglish).
- **Hook titles.** An AI-written headline burned into the top of each short for its opening seconds.
- **Safe zones.** Captions and the hook stay clear of the buttons and description TikTok, YouTube Shorts and Instagram Reels draw over a short, and the clip editor can show what each app covers.
- **Ready to post.** A title, description, hashtags and thumbnail for every clip, in `clips/<id>/metadata.json`, with copy buttons in the app.
- **Shorts and long cuts.** 15–90 s vertical shorts and 5–10 min 16:9 cuts of a whole match, round or boss fight.
- **Cost control.** A cost estimate before any AI spending and a cap per run ($1.00 by default). Typical spend is a few cents per stream.
- **Your keys stay yours.** Add keys in **Settings → API keys** (saved in your system keychain, never a file) or as environment variables. They are removed from every log and output file.
- **Fast on a laptop.** Hardware encoding with VideoToolbox, NVENC or x264. Runs well on Apple Silicon; no NVIDIA GPU needed.
- **Real-time progress.** Every pipeline step streams to the browser while your video processes.
- **Edit plans.** Every clip is a JSON edit plan. Tweak it and re-render without running detection again.
- **Free tools.** Caption any video (`buckclips caption`, 9:16 or 16:9) and export SRT or WebVTT subtitles (`buckclips subtitles`), see [docs/tools.md](docs/tools.md).

## What works without API keys

The heavy parts are free and run on your machine. You only pay for the AI you choose to plug in, and a cost cap stops it at $1.00 per run by default.

| Feature | Powered by | Cost |
|---|---|---|
| Video download from YouTube, Twitch, Kick and 1000+ sites | yt-dlp | $0 |
| Live stream recording, from a link or from OBS | FFmpeg | $0 |
| Chat replay (YouTube, chat-file import) | yt-dlp, built-in importers | $0 |
| Transcription with word timings | Local mlx-whisper (Apple Silicon) or faster-whisper | $0 |
| Highlight detection: loudness, screams, motion, scene cuts, chat hype, transcript cues | Built-in signals | $0 |
| Crowd signals: YouTube "most replayed", Twitch viewer clips | yt-dlp, Twitch API (free app key) | $0 |
| Facecam detection and 9:16 layouts | Bundled YuNet model, FFmpeg | $0 |
| Word-by-word animated captions, Latin and Devanagari | FFmpeg + ASS subtitles (libass) | $0 |
| Rendering and thumbnails | FFmpeg with VideoToolbox, NVENC or x264 | $0 |
| Simple titles and hashtags | Built-in fallback | $0 |
| Ranking, frame checks, hooks and titles with a local model | Ollama, LM Studio or any OpenAI-compatible server | $0 |
| Alerts when clips are ready | Discord, Telegram, webhooks | $0 |
| Autopilot (clip every new video on a channel) | yt-dlp | $0 |

**With an AI key** (any provider, or a free local Ollama model), buckclips also compares the candidates and picks the best ones, checks their frames for menus and lobbies, writes the hook line burned into each short, and writes better titles, descriptions and hashtags. Typical spend is a few cents per stream. Hosted transcription (for example Groq, about $0.04 per hour of video) is optional.

## How much does it cost?

buckclips is free. You provide the computer, and you pay only for the AI you choose to use. Most runs cost a few cents per stream, and the cost cap stops a run at $1.00 by default.

| Service | Free option | Paid cost | Used for |
|---|---|---|---|
| **Local models** (Whisper; Ollama, LM Studio or any OpenAI-compatible server) | **Free, your hardware** | $0 | Transcription; ranking and titles with a local model ([how](docs/providers.md#free-local-ai)) |
| **Anthropic Claude** (default) | No | A few cents per stream | Ranking moments, frame review, hooks, titles |
| **Google Gemini, OpenAI, OpenRouter** | Gemini has a free tier | Pay per use | The same, with the provider you already have |
| **Groq** | Free tier available | About $0.04 per hour of video | Fast hosted transcription (optional) |
| **Twitch API** | **Free app key** | $0 | The Twitch viewer-clips signal (optional) |

**Bottom line:** with local transcription and no AI key, clipping costs nothing. With one AI key, a typical stream costs a few cents: measured, **$0.03** for a 6-minute gameplay run with Claude, and at most about **$0.21 for an hour** of video. Times and costs per step: [benchmarks](docs/benchmarks.md).

## buckclips vs competitors

| Feature | buckclips | Opus Clip | Klap | Vizard |
|---|---|---|---|---|
| Price | **Free self-hosted**<br>Cloud: coming soon | $15/mo Starter<br>$29/mo Pro | $14.50/mo yearly<br>$29 monthly | Credits per minute uploaded |
| Self-hosted | **Yes** | No | No | No |
| Open source | **Yes** | No | No | No |
| Free-plan watermark | **Never** | Yes | No free plan<br>(1 trial video) | — |
| Usage limits | **None** | Credits (60/mo free) | 100 clips/mo on Basic | 60 credits/mo free |
| Bring your own AI key (any provider, or local Ollama) | **Yes** | No | No | No |
| Transcription on your own computer | **Yes** | No | No | No |
| AI clip detection | Yes | Yes | Yes | Yes |
| Smart 9:16 reframing | Yes | Yes | Yes | Yes |
| Word-by-word captions | Yes | Yes | Yes | Yes |
| Facecam stacked over gameplay | **Yes**, detected automatically | — | — | — |
| Chat, scream and motion signals for gaming | **Yes** | — | — | — |
| Clips while you're still live | **Yes**, plus "Clip that!" | — | — | — |
| Hindi and Hinglish captions (Devanagari) | **Yes** | — | — | — |
| Autopilot for new videos on a channel | **Yes**, any channel or playlist | Your own verified YouTube channel (Starter+) | — | — |
| MCP server for AI agents | **Yes** | Pro plan | — | — |
| Free AI on your own computer (Ollama, LM Studio) | **Yes** | No | No | No |
| Discord, Telegram and webhook alerts | **Yes** | — | — | — |
| Virality score per clip | Score with the reasons behind it | Starter+ | Yes | — |
| B-roll | No | Starter+ (3 clips/mo), more on Pro | Yes | — |
| Post and schedule to social platforms | No: download and post yourself (Cloud: planned) | Starter: 3 platforms<br>Pro: 9 | Yes, 5 platforms | Yes |
| Clips stay on your computer | **Yes** | No | No | No |

Competitor cells come from their public pricing pages, checked December 2026; "—" means we haven't confirmed it either way. Prices and features change, so check their sites before you decide. Corrections are welcome as an issue or pull request.

## Where buckclips is different


- **It hears more than the words.** Transcript-only clippers miss wordless moments. buckclips also scores loudness and screams, chat speed and emotes, motion and scene cuts, plus crowd signals (Twitch viewer clips and YouTube "most replayed"), so clutch plays are found as well as the best lines of a podcast.
- **Picks you can check.** A vision model rejects menus, lobbies and BRB screens, and every clip records which signals chose it.
- **Works with any AI, or none.** Any provider through LiteLLM, or a local model; with no key at all, clips still come from the signals. A cost cap stops each run ($1.00 by default).
- **Hands-off.** Autopilot clips every new video on a channel and records its live streams, live clipping makes clips while you're still streaming, and alerts tell you on Discord or Telegram.
- **Every way in, MIT-licensed.** A Python library, CLI, local web app, REST API and MCP server, free for commercial use.

## Technical pipeline

Each step is a stage that reads and writes JSON files in the project folder, so any step can be re-run on its own ([pipeline.md](docs/pipeline.md)).

### Clip generator (VODs and files)

1. **Probe**: yt-dlp reads the video's metadata, chapters and YouTube "most replayed" heatmap; FFprobe checks local files.
2. **Ingest**: a low-resolution proxy and 16 kHz audio, downloaded in stages for long VODs so only the needed parts come at full quality.
3. **Chat**: YouTube chat replay through yt-dlp, or an imported chat file (TwitchDownloader, buckclips JSONL).
4. **Transcribe**: mlx-whisper on Apple Silicon, faster-whisper on CUDA or CPU, or a hosted API, with word timings, voice detection and language detection.
5. **Signals**: loudness, screams and onsets, voice, motion, scene cuts, static screens, transcript cues, chat velocity and hype, crowd heatmap.
6. **Candidates**: signals are normalised and fused into one score per second; peaks become short candidates (15–90 s) and long segments (5–10 min), snapped to cuts, pauses and sentences, each with a record of why.
7. **Rank**: an LLM scores the candidates in batches, compares the best ones and writes a hook; a vision model reviews 8 frames of each and rejects menus, lobbies and BRB screens. Without a key, signal ranking is used.
8. **Layout**: YuNet finds the facecam; each clip gets a stacked, inset, crop-follow or fit 9:16 layout.
9. **Plan**: every clip becomes a JSON edit plan: times, crop, captions, hook.
10. **Render**: one FFmpeg command per clip with ASS word-by-word captions, the hook, loudness normalisation and hardware encoding (VideoToolbox, NVENC, x264).
11. **Package**: title, description, hashtags and a thumbnail from the sharpest frame near the peak.

### Live clipping

1. **Record**: yt-dlp and FFmpeg record a YouTube or Twitch stream in segments, or OBS streams to a local RTMP address (`rtmp://127.0.0.1:1935/live`); live chat is followed alongside.
2. **Drafts**: when chat or the volume jumps far above the stream's last 5 minutes, a 40-second clip is made about 30–60 seconds after the moment, with no AI deciding.
3. **AI windows**: every 5 minutes the newest stretch goes through the full pipeline (transcription, signals, AI ranking and frame review), up to 2 clips per window, and confirms or drops the drafts. AI spend is capped at $0.50 per hour of stream.
4. **Clip that!**: a button, hotkey or `buckclips clip` turns the last 60 seconds into a clip straight away.
5. **Best of**: after the stream, the whole session is ranked together and its best clips are rendered at full quality, reusing the transcripts already made.

## Architecture

```
 ┌───────────────────────────────────────┐   ┌──────────────────────┐   ┌──────────────────────┐
 │  Web app: Next.js static export       │   │  CLI                 │   │  MCP server (stdio)  │
 │  (served by the local server)         │   │  buckclips run …     │   │  buckclips mcp       │
 │  Create · Library · Jobs · Live       │   │                      │   │  Claude Code, Cursor │
 │  Autopilot · Settings                 │   │                      │   │                      │
 └───────────────────┬───────────────────┘   └──────────┬───────────┘   └──────────┬───────────┘
                     │ HTTP /api/v1 + server-sent events│                          │
                     ▼                                  │                          ▼
 ┌───────────────────────────────────────┐              │               (same job store)
 │  FastAPI · 127.0.0.1:8765             │              │
 │  Job manager: each job in its own     │              │
 │  child process, cancel, progress      │              │
 │  Autopilot: checks watched channels   │              │
 └───────────────────┬───────────────────┘              │
                     ▼                                  ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │  Engine: core/ (Python library `buckclips`)                              │
 │                                                                          │
 │  ingest ──── yt-dlp (1000+ sites), local files, chat replay, live record │
 │  transcribe ─ mlx-whisper · faster-whisper · hosted API                  │
 │  signals ─── loudness · screams · motion · cuts · chat hype · cues       │
 │  detect ──── fuse signals → candidates → AI rank + frame review          │
 │  layout ──── facecam detection (YuNet) → stacked / inset / crop          │
 │  render ──── one FFmpeg command per clip, ASS captions, HW encoding      │
 │  package ─── title · description · hashtags · thumbnail                  │
 └───────┬───────────────────────┬──────────────────────┬───────────────────┘
         ▼                       ▼                      ▼
 ┌────────────────────┐ ┌─────────────────────────┐ ┌───────────────────────┐
 │  SQLite job store  │ │  Project folders        │ │  External APIs        │
 │  System keychain   │ │  media · transcript     │ │  (your own keys,      │
 │  (AI keys)         │ │  plans · clips · thumbs │ │  any LiteLLM provider)│
 └────────────────────┘ └─────────────────────────┘ └───────────────────────┘
```

Every stage reads and writes JSON files in the project folder, so any stage can be re-run on its own and results are cached. Every clip is a JSON edit plan. See [architecture](docs/architecture.md) and [pipeline](docs/pipeline.md).

## Tech stack

| Layer | Technology |
|---|---|
| Engine | Python 3.12, Pydantic, NumPy, OpenCV (YuNet face detection), yt-dlp, FFmpeg with libass |
| Transcription | mlx-whisper (Apple Silicon), faster-whisper (CUDA/CPU), Silero VAD, or a hosted API |
| AI | LiteLLM: Claude, Gemini, OpenAI, OpenRouter, Groq, Ollama and any other LiteLLM provider |
| Server | FastAPI, SQLite job store, child process per job, server-sent events, MCP Python SDK |
| CLI | Typer |
| Web app | Next.js 16 and React 19, exported as static files |
| Packaging | uv workspace, Docker and Docker Compose |

## Security and privacy

- **Localhost only.** The server listens on 127.0.0.1 and answers only to `localhost` host names, which blocks DNS-rebinding; state-changing requests from other web origins are refused.
- **Keys stay secret.** Keys saved in Settings go to the system keychain, never a file; keys and key-shaped strings are removed from every log, artifact and error ([ADR 0020](docs/decisions/0020-secret-redaction-at-sinks.md)).
- **Your content stays local.** Videos, transcripts and clips stay on your computer. Only the text and frames needed for ranking go to the AI provider you chose.
- **Isolated jobs.** Every job runs in its own child process, so a crashed or cancelled download or render can't take the app down.
- **Non-root container.** The Docker image runs as a dedicated `buckclips` user, with the port published on 127.0.0.1 only.
- **Upload limit.** Uploads are capped at 50 GB, and file paths are checked to stay inside the project.

Found a security issue? See [SECURITY.md](SECURITY.md).

## Your responsibility

**Only clip content you own or have permission to use.** Respect the platforms' terms of service and the creators whose streams you process. buckclips is a tool, and you are responsible for how you use it and what you publish.

## Documentation

Everything beyond this page lives in [`docs/`](docs/):

| Guide | What it covers |
|---|---|
| [Setup](docs/setup.md) | Docker, macOS, Linux and Windows installs, letting a coding agent install it, first-run checklist |
| [Benchmarks](docs/benchmarks.md) | Measured speed and AI cost per run on an M1 Pro |
| [Self-hosting tutorial](docs/self-hosting.md) | Step by step with Docker Compose: keys, verifying, updating, backups, FAQ |
| [Configuration](docs/configuration.md) | Every setting and environment variable |
| [App guide](docs/app-guide.md) | The web app's screens and workflows, and open source vs hosted |
| [Architecture](docs/architecture.md) | How the CLI, web app, job server and pipeline fit together |
| [Pipeline stages and artifacts](docs/pipeline.md) | What each stage reads and writes |
| [API reference](docs/api.md) | The local REST API, server-sent events and the MCP server |
| [Development](docs/development.md) | Running from source, tests, the web UI, contributing workflow |
| [Troubleshooting](docs/troubleshooting.md) | Fixes for the common ways things go wrong |

Topic guides: [highlight detection](docs/highlight-detection.md), [live streams](docs/live.md), [captions](docs/captions.md), [layouts and the facecam](docs/layouts.md), [AI and transcription providers](docs/providers.md), [alerts](docs/alerts.md), [extending buckclips](docs/extending.md), [deployment notes](docs/deployment.md), [release checklist](docs/release-checklist.md) and the [architecture decisions](docs/decisions/).

## Star history

[![Star history chart](https://api.star-history.com/svg?repos=noobiekode/buckclips&type=Date)](https://star-history.com/#noobiekode/buckclips&Date)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). AI coding agents should read [AGENTS.md](AGENTS.md).

## License

MIT; see [LICENSE](LICENSE). Third-party licences are listed in [NOTICE](NOTICE).

Made by [Rohit Pandey (noobiekode)](https://www.noobiekode.com), an indie developer from India.
