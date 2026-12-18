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

Keys are read from the environment or `.env` (git-ignored) and never stored in settings, artifacts or logs. If a provider error quotes your key back, buckclips replaces it with `[REDACTED]` before anything is written or printed (ADR 0020). If you ever find a key in a buckclips output file, please report it privately as described in [SECURITY.md](https://github.com/noobiekode/buckclips/blob/main/SECURITY.md).

## Hindi/Hinglish (or another language) came out as English

If the transcript reads like an odd English translation, Whisper was transcribing in the wrong language. buckclips detects the language from 15 samples across the stream and favours the streamer's language over English game dialogue, and it records what it saw in `<project>/transcribe/language.json`.

Game sound can hide the language almost completely: on a Hindi BGMI stream, Whisper scored Hindi at most 0.14 in every sample. So buckclips also uses clues from the stream itself: the platform's language tag, and a chat written in Hindi (Devanagari, or romanized Hindi such as "bhai", "kya", "nahi"). With a clue, Hindi wins on a much lower score. When the clue and the audio still disagree, the run says so. Pin the language then:

```bash
buckclips run --language hi <url>        # or: transcribe.language = "hi" in buckclips.toml
buckclips live --language hi <url>       # live clipping too (and "Spoken language" on the Live page)
```

Changing the language re-transcribes; download and analysis media are reused. Hindi is written in Devanagari; English words the streamer uses are usually spelled in Devanagari too.

## Transcription is slow on gameplay-heavy streams

Whisper decodes game audio and music as well as speech unless voice activity detection runs first. On Apple Silicon `silero-vad` is installed with buckclips; if `buckclips run` warns that it's unavailable, run `uv sync`. faster-whisper always has it. Note that in-game dialogue is speech too, so story games with lots of voiced dialogue stay slower than shooters.

## The first run seems stuck at "transcribe"

The first run downloads the speech model (Whisper large-v3 turbo, about 1.6 GB), and the progress line says "downloading the speech model". On a slow connection this takes several minutes; it happens once. To fetch it ahead of time, run any short local file through `buckclips run`. To use a smaller model temporarily: `BUCKCLIPS_TRANSCRIBE__MLX_MODEL=mlx-community/whisper-small-mlx`.

## The facecam layout picked the wrong thing (or none)

Open `<project>/facecam_debug.jpg`: faces are outlined in green, the detected cam in yellow. If it's wrong, set it yourself (fractions of the frame, or source pixels) and re-render:

```bash
uv run buckclips render buckclips-projects/<project> --facecam 0.75,0,0.25,0.3
uv run buckclips render buckclips-projects/<project> --facecam none    # plain crop instead
```

VTuber avatars, masks, heavy camera filters and dark cams often aren't detected as faces; use `--facecam` for those. Live clipping takes it too, as fractions: `buckclips live <url> --facecam 0,0.62,0.27,0.38` (or `none`). See [layouts.md](layouts.md).

## Hindi captions look odd ("sabskraib")

Without an AI key (or when the budget runs out), Devanagari is romanized by built-in rules, which spell English loanwords phonetically. With a key, the cheap model writes them properly ("subscribe"). You can also fix any word in `plans/<id>.json` (`captions.display`) and run `buckclips render`. See [captions.md](captions.md#hindi-and-hinglish-script).

## Videos don't play in gallery.html

Some browsers won't play videos from a page opened straight from disk, and can't seek in them. Serve it instead:

```bash
uv run buckclips gallery buckclips-projects/<project> --serve --open
```

It serves only that project folder, only to this computer (127.0.0.1). Stop it with Ctrl+C.

## My computer gets hot during a run

Transcription (GPU) and rendering (video encoder) are heavy by nature. They only run while `buckclips run`/`render` is working; nothing stays in the background afterwards. Long 16:9 cuts take the longest to render. To make lighter, faster test renders: `BUCKCLIPS_RENDER__QUALITY=draft` or `--max-height 720`.

