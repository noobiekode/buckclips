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

## "This link is a playlist or channel"

buckclips clips one video at a time. Open the specific VOD and copy its URL. On Twitch, that's `https://www.twitch.tv/videos/<id>`.

## "The stream just ended and the platform is still processing the VOD"

Platforms publish an incomplete VOD for a while after a stream ends: formats and chat replay are missing. Wait (usually minutes, sometimes hours) and run again.

## Chat isn't used

Run `cat <project>/chat.json | head`. If `available` is `false`, its `note` says why. YouTube chat replay is fetched automatically. For Twitch or Kick, export the chat with [TwitchDownloader](https://github.com/lay295/TwitchDownloader) (`chatdownload` to JSON) and pass `--chat chat.json`.
