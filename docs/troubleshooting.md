# Troubleshooting

Run `buckclips doctor` first. It checks most of the issues below and prints the fix.

## Captions are missing / "ffmpeg has no libass"

**Every Mac hits this.** Homebrew's default `ffmpeg` formula is built without libass, so the `subtitles` filter that burns in captions doesn't exist. `buckclips doctor` shows it as:

```
captions (libass)   warn   /opt/homebrew/bin/ffmpeg has no libass: clips will render WITHOUT burned-in captions
                           fix: brew install ffmpeg-full — …
```

**Fix (macOS):**

```bash
brew install ffmpeg-full
buckclips doctor          # captions (libass) should now say ok
```

`ffmpeg-full` is keg-only: it installs next to Homebrew's `ffmpeg` without replacing it, and you don't need to unlink anything or change `PATH`. buckclips looks for it at `/opt/homebrew/opt/ffmpeg-full/bin` (Apple Silicon) and `/usr/local/opt/ffmpeg-full/bin` (Intel) before falling back to `ffmpeg` on `PATH`.

**Still warns after installing?** You've probably pinned a build with `paths.ffmpeg` in `buckclips.toml` or `BUCKCLIPS_PATHS__FFMPEG` in `.env`. Remove that setting, or point it at `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg`. Doctor says so when this is the case.

**Linux:** distribution packages (`sudo apt install ffmpeg`, `sudo dnf install ffmpeg`) include libass. **Windows:** `winget install Gyan.FFmpeg` (the full build).

Without libass, clips still render, but without burned-in captions; `.srt` and `.ass` sidecar files are written instead.

## YouTube: "Sign in to confirm you're not a bot"

YouTube rate-limits anonymous downloads. Use cookies from a browser where you're logged in:

```bash
BUCKCLIPS_INGEST__COOKIES_FROM_BROWSER=chrome buckclips run <url>
```

Also make sure a JavaScript runtime (`deno`) is installed, and that yt-dlp is recent (`buckclips doctor` shows its version).

## "This link is a playlist or channel"

buckclips clips one video at a time. Open the specific VOD and copy its URL. On Twitch, that's `https://www.twitch.tv/videos/<id>`.

## "The stream just ended and the platform is still processing the VOD"

Platforms publish an incomplete VOD for a while after a stream ends: formats and chat replay are missing. Wait (usually minutes, sometimes hours) and run again.

## Chat isn't used

Run `cat <project>/chat.json | head`. If `available` is `false`, its `note` says why. YouTube chat replay is fetched automatically. For Twitch or Kick, export the chat with [TwitchDownloader](https://github.com/lay295/TwitchDownloader) (`chatdownload` to JSON) and pass `--chat chat.json`.

## The run waits for a cost confirmation (CI, scripts, cron)

The CLI only asks when the LLM estimate is above `cost.confirm_above_usd` **and** it's attached to a terminal. With no terminal (CI, cron, piped input) it never waits: it continues, and the cost cap still applies. To skip the question in a terminal too, pass `--yes`. To change the cap for one run, pass `--max-cost 2.50` (`--max-cost 0` removes it):

```bash
buckclips run --yes --max-cost 0.25 <url>
```

## Is my API key safe?

Keys are read from the environment or `.env` (git-ignored) and never stored in settings, artifacts or logs. If a provider error quotes your key back, buckclips replaces it with `[REDACTED]` before anything is written or printed (ADR 0020). If you ever find a key in a buckclips output file, please report it privately as described in [SECURITY.md](../SECURITY.md).
