# Troubleshooting

Run `buckclips doctor` first. It checks most of the issues below and prints the fix.

## Captions are missing / "ffmpeg has no libass"

Homebrew's default `ffmpeg` is built without libass, so the `subtitles` filter doesn't exist. Install the full build:

```bash
brew install ffmpeg-full
```

buckclips auto-detects it at `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg`. To point at another build, set `BUCKCLIPS_PATHS__FFMPEG=/path/to/ffmpeg`. Without libass, clips still render, but without burned-in captions; `.srt` and `.ass` sidecar files are written instead.

## YouTube: "Sign in to confirm you're not a bot"

YouTube rate-limits anonymous downloads. Use cookies from a browser where you're logged in:

```bash
BUCKCLIPS_INGEST__COOKIES_FROM_BROWSER=chrome buckclips run <url>
```

Also make sure a JavaScript runtime (`deno`) is installed, and that yt-dlp is recent (`buckclips doctor` shows its version).
