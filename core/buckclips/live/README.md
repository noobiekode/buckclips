# `buckclips.live`

**Job:** live-stream clipping ([ADR 0027](../../../docs/decisions/0027-live-clipping.md), user guide [docs/live.md](../../../docs/live.md)). Built so far: **L1, the recorder** and **L2, live chat**.

## Public interface

| Name | What it does |
|---|---|
| `Recorder(ws, settings, source, mode, tools, ...)` | `run(stop_event)` records until the stream ends, a time limit, or stop. Writes `live/segments/*.ts`, `live/segments.jsonl`, `live/audio.pcm`, `live/session.json`. |
| `resolve_live(url, settings)` | yt-dlp → the live HLS URL and headers; raises `IngestError` for upcoming/ended/unsupported. Called again after each reconnect (live URLs expire). |
| `chat.start_chat(ws, settings, url, platform, stop, warn)` | Starts the Twitch (official anonymous IRC) or YouTube (yt-dlp live chat in a child process) reader; appends to `live/chat_raw.jsonl` with wall-clock times. |
| `chat.chat_log(ws, start, end)` | Chat on the stream timeline (`t = wall - session.wall_start`) as a normal `ChatLog`, for the chat signals. |
| `rtmp_url(port)` | The OBS-mode address, always `rtmp://127.0.0.1:<port>/live/stream`. |
| `open_session(source, settings, started, label)` | Workspace `live-<label>-<local date>-<time>`. |

## How the timeline works

FFmpeg stream-copies into MPEG-TS segments and writes a CSV line as each one closes. The recorder maps FFmpeg's times to one **stream timeline**: run 0 starts at 0; after a reconnect, the next run starts at the previous end plus the measured offline time (recorded as a `Gap`, filled with silence in `audio.pcm`). Each segment's audio is padded/trimmed to its exact timeline length, so `audio.pcm` never drifts.

## Rules

- Never re-encode while recording (CPU); never listen on anything but 127.0.0.1.
- The newest segment is never deleted by the disk cap.
- Tests feed local files through a fake resolver and push RTMP in real time from a local file; no third-party streams.
