# Setup

There are two ways to install buckclips on your own machine. Docker is the quickest on any OS. A local install is faster on a Mac, because it uses Apple Silicon for transcription and encoding.

## Option A: Docker (any OS)

You need Docker with Compose v2 and Git.

```bash
git clone https://github.com/noobiekode/buckclips && cd buckclips
cp .env.example .env              # optional: add one AI key, e.g. ANTHROPIC_API_KEY
docker compose up                 # first build takes a while; then open http://localhost:8765
```

The [self-hosting tutorial](self-hosting.md) walks through this step by step, with checks, updates and backups.

## Option B: local install on macOS (Apple Silicon, recommended)

```bash
brew install uv ffmpeg-full deno node pnpm
git clone https://github.com/noobiekode/buckclips && cd buckclips
cp .env.example .env
uv sync                           # installs everything, including mlx-whisper, ~5 min
uv run buckclips doctor           # checks ffmpeg, captions, encoder and keys
uv run buckclips serve            # the web app; or `uv run buckclips run <link>` for the CLI
```

- Install **`ffmpeg-full`**, not `ffmpeg`. Homebrew's plain `ffmpeg` has no libass, so captions can't be burned in ([ADR 0019](decisions/0019-ffmpeg-build-requirements.md)).
- **`deno`** is the JavaScript runtime yt-dlp needs for full YouTube support.
- **`node`** and **`pnpm`** build the web UI the first time you run `buckclips serve` from a clone. You don't need them for the CLI.

## Option C: local install on Linux

Install `uv`, Git, an FFmpeg built with libass (most distribution builds have it) and, for the web UI, Node.js and pnpm. On Ubuntu or Debian:

```bash
sudo apt install -y git ffmpeg nodejs npm
curl -LsSf https://astral.sh/uv/install.sh | sh
npm i -g pnpm
```

Then:

```bash
git clone https://github.com/noobiekode/buckclips && cd buckclips
cp .env.example .env
uv sync                           # add --extra cuda on an NVIDIA machine for faster-whisper on the GPU
uv run buckclips doctor
uv run buckclips serve
```

## Option D: local install on Windows

buckclips runs natively on Windows 10 and 11 (its test suite runs on Windows in CI). In PowerShell:

```powershell
winget install astral-sh.uv Gyan.FFmpeg DenoLand.Deno OpenJS.NodeJS Git.Git
npm i -g pnpm
git clone https://github.com/noobiekode/buckclips; cd buckclips
copy .env.example .env
uv sync
uv run buckclips doctor
uv run buckclips serve
```

- `Gyan.FFmpeg` is a full build with libass, so captions can be burned in.
- Open a new terminal after `winget install` so the new tools are on your PATH.
- Transcription runs on the CPU (or an NVIDIA GPU with `uv sync --extra cuda`); it's slower than on Apple Silicon.
- Docker (option A) and WSL 2 with the Linux steps work too.

## Let a coding agent install it

Paste this into Claude Code, Cursor or another coding agent, in any folder:

```text
Install buckclips (https://github.com/noobiekode/buckclips) on this computer.
Follow docs/setup.md for my operating system, then run `uv run buckclips doctor`
and fix anything it reports. Start the web app with `uv run buckclips serve` and
tell me the address. Don't add any API keys; I'll do that in Settings.
```

## First-run checklist

- [ ] `buckclips doctor` (or **Settings → System check** in the app) shows no red items. It tells you the fix for each one.
- [ ] An AI key is set, in **Settings → API keys** or in `.env`. One key is enough. Without one, clips are still found from the audio, video and chat signals, with simpler titles.
- [ ] Your first run downloads the Whisper speech model (about 1.6 GB) once. On a slow connection this takes several minutes.
- [ ] Before any AI spending you see an estimate and the cap ($1.00 per run by default). Change it with `--max-cost` or `BUCKCLIPS_COST__MAX_USD_PER_RUN`.
- [ ] Try a short video first (10–20 minutes) to check everything end to end before a 4-hour VOD.
- [ ] If YouTube says "Sign in to confirm you're not a bot", see [troubleshooting](troubleshooting.md#youtube-sign-in-to-confirm-youre-not-a-bot).

Next: the [app guide](app-guide.md) for the web app, or [configuration](configuration.md) for every setting.
