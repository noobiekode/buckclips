# 0027. Live-stream clipping: recorder, two-speed detection, live chat

- Status: accepted (2026-11-24, with the recommended defaults L-D1..L-D6); L1–L5 built 2026-11-24. L5 runs as `buckclips best-of` rather than automatically, to spare the laptop right after a stream.
- Date: 2026-11-24
- Related: 0003, 0007, 0008, 0009, 0023–0026

## Context

The headline feature: point buckclips at a YouTube or Twitch stream **while it's live** and get finished clips (captions, layout, title, thumbnail) during the stream. Today live URLs are refused (`ingest/ytdlp.py`). What we learned:

- **OpusClip** (commercial) clips live streams in 15–60 minute chunks, so clips arrive long after the moment.
- Cutting on chat spikes alone, with no AI review, catches noise as well as moments.
- Recording one ever-growing file is fragile, and re-encoding the whole stream while recording costs steady CPU.

Everything after "we have a stretch of media and a chat log" already exists for VODs: transcription, signals, detection, ranking, plan, render, package. Live mode should reuse that pipeline, not fork it.

## Decision

### Command and lifecycle

```
buckclips live <url>               # YouTube Live or Twitch channel/stream URL
buckclips live --rtmp              # OBS streams to rtmp://127.0.0.1:1935/live (any platform)
buckclips clip <session> [--last 60]   # "clip that!": save the last N seconds now
```

A live **session** is a project workspace like any other (`buckclips-projects/<id>/`), plus `live/`. The command runs until the stream ends or Ctrl+C, then (L5) turns the recording into a normal VOD project so a "best of the stream" pass can rank everything together with the usual stages.

### L1 Recorder: stream copy into time-stamped segments

- yt-dlp resolves the live HLS/DASH URL in a child process (cookies supported, as for VODs). FFmpeg reads it and writes **stream-copied** MPEG-TS segments (`-c copy -f segment`, 10 s each), so recording costs almost no CPU, the thing the owner's hot laptop needs.
- Each segment is logged in `live/segments.jsonl` with its **stream time** (from FFmpeg's segment list and PTS), so every later stage works in one continuous time axis, like source seconds on a VOD.
- **Resilience:** on a dropped connection the recorder resolves the URL again and continues, recording the gap in `segments.jsonl`; long gaps end the session.
- **Rolling buffer with caps:** `live.keep_minutes` (default: keep everything for the end-of-stream pass) and `live.max_disk_gb` (default 20). Over the cap, the oldest segments not inside any clip are deleted, with a warning.
- **OBS mode:** FFmpeg listens on RTMP at **127.0.0.1 only** (never 0.0.0.0), so a streamer can send the same output to buckclips as to the platform.
- A per-session **audio track** (16 kHz WAV, appended as segments land) feeds transcription and audio signals without re-reading video.

### L2 Live chat

- **Twitch:** the official, documented anonymous IRC-over-WebSocket chat (`justinfan` login, read-only, no account or credentials). This also covers ADR 0008's Twitch question for live use.
- **YouTube:** the live chat feed via yt-dlp's `live_chat` extraction where it works live; otherwise a small poller of the same InnerTube endpoint, isolated as an optional, replaceable plugin (`buckclips.chat_sources`), because it is undocumented.
- Messages are appended to `live/chat.jsonl` in the existing buckclips JSONL format with stream times, so the chat signals work unchanged. Chat is optional: no chat means audio/video/transcript only, as for VODs.

### L3 Two-speed detection

**Fast path: seconds, no AI.** Every 2 s, compute on the newest audio and chat: loudness and onset z-scores and chat velocity/hype, against **this stream's** running baselines (the same robust z-scores as `detect.fusion`, updated incrementally). When the fused score crosses the trigger (default: as strong as a VOD top-10 % peak, and at least 60 s since the last trigger), mark a **moment**. Once 15 s after it are recorded, cut a backdated window (25 s before, 15 s after, snapped later) and render a **draft clip** with the existing plan/render stages: crop or facecam layout, captions from a quick transcription of just that window. Target: **draft ~20–40 s after the moment.**

**Smart path: minutes, with AI.** Every `live.window_minutes` (default 5) of stream, the newest window plus 1 minute of overlap goes through the normal stages: `transcribe` (that stretch only, checkpointed), `signals`, `detect.candidates`, `detect.rank` (LLM + vision), `plan`, `render`, `package`. It **confirms, improves or drops** fast-path drafts that fall in the window (dropped drafts are marked, not deleted) and adds moments with no spike (a funny line, a clever play). Target: **final clips 1–3 min after the moment** (OpusClip: 15–60).

Both paths write normal artifacts per window under `live/windows/<n>/` and a session-level `clips/index.json`, so the gallery, `buckclips render` and later the UI work unchanged.

### L4 "Clip that!"

`buckclips clip <session> --last 60` (and a key press in the `live` terminal; later a button in the UI) saves the last N seconds immediately as a clip with captions and the session's layout. No AI decides it, so it's instant and free. Chat commands such as `!clip` are **opt-in** (D8), off by default.

### Costs and machine load

- AI spend is capped **per hour of stream**: `cost.max_usd_per_hour` (default $0.50). Each window gets its share; a window that would exceed it uses signal ranking, as VODs do. The session summary shows spend so far.
- Heavy work is serialised: one transcription/render at a time, recording never blocks. `live.quality = "draft"` (default for live) renders faster drafts; finals can re-render at high quality after the stream. This keeps the laptop usable during a stream.

### Rights and safety

The rights notice is shown at start. buckclips records only what the user points it at, stores everything locally, and never re-streams. RTMP listens on 127.0.0.1 only.

## Build order

| Step | What | Done when |
|---|---|---|
| L1 | Recorder (yt-dlp + FFmpeg segments, reconnect, caps, RTMP) | A 10-minute test stream is recorded with correct stream times and survives a dropped connection |
| L2 | Twitch IRC chat, then YouTube live chat | Messages land in `live/chat.jsonl` with stream times |
| L3a | Fast path (incremental baselines, trigger, draft render) | A synthetic "live" stream (a local file played in real time over RTMP) yields drafts at the known bursts within 40 s |
| L3b | Smart path (windowed pipeline, confirm/drop drafts) | Final clips per window with the usual quality |
| L4 | `buckclips clip` / key press | The last 60 s saved in under 20 s |
| L5 | End-of-stream VOD pass | The session becomes a normal project with a best-of ranking |

Tests use synthetic media "streamed" in real time from a local file over RTMP, so no third-party streams are needed (ADR 0015).

## Alternatives considered

- **Chunks of 15–60 min (OpusClip):** simplest, but clips arrive far too late for a streamer who wants to post during the stream.
- **One growing file:** cutting from a file that's still being written is fragile, and a crash loses the recording.
- **Re-encoding while recording:** steady CPU load for the whole stream; stream copy costs almost nothing.
- **A separate live pipeline:** two copies of detection and rendering to keep in sync; windows over the existing stages avoid that.
- **streamlink instead of yt-dlp:** good for Twitch, but yt-dlp already handles both platforms, cookies and our child-process model.

## Decisions for the owner

| # | Decision | Recommendation |
|---|---|---|
| L-D1 | Smart-path window | 5 minutes |
| L-D2 | Per-hour AI cap default | $0.50 per hour of stream |
| L-D3 | Keep the whole recording by default (for the end-of-stream pass) | Yes, capped at 20 GB |
| L-D4 | `!clip` chat command | Opt-in, off by default (D8) |
| L-D5 | Live renders | Draft quality during the stream; high quality re-render at the end |
| L-D6 | YouTube live chat via an undocumented endpoint | Yes, as an optional plugin that fails gracefully |

## Consequences

- `ingest.probe` stops refusing live URLs when called from `buckclips live`, and keeps refusing them for `buckclips run` (with a hint to use `live`).
- Stages need to accept a time window (start/end) instead of always the whole source; this also helps VODs (re-running one stretch).
- The desktop app's live view (Phase 5) is a UI over the same session files.
