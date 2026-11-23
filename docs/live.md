# Live streams

> **Status:** step L1 of live clipping ([ADR 0027](decisions/0027-live-clipping.md)): buckclips **records** a live stream, ready for clipping. Clipping *during* the stream (chat, fast draft clips, AI review every few minutes) comes in the next steps.

## Record a YouTube or Twitch stream that's live now

```bash
uv run buckclips live https://www.twitch.tv/<channel>
uv run buckclips live "https://www.youtube.com/watch?v=<live-video-id>"
uv run buckclips live https://www.twitch.tv/<channel> --minutes 10   # stop after 10 minutes
```

Press **Ctrl+C** to stop; the current segment is finished first. The status line shows recorded time, segments, disk use and reconnects.

## Record from OBS (any platform, or before you go live)

```bash
uv run buckclips live --obs
```

In OBS: **Settings → Stream → Service: Custom**, **Server:** `rtmp://127.0.0.1:1935/live`, **Stream Key:** `stream`, then Start Streaming. buckclips listens on this computer only (127.0.0.1); nothing on your network can connect. The session ends when OBS stops streaming. To stream to your platform and to buckclips at the same time, use an OBS multi-output plugin or a second output.

## What gets recorded

Each session is a folder `buckclips-projects/live-<channel>-<date>-<time>/`:

| File | What |
|---|---|
| `live/segments/NNNNNN.ts` | The stream, copied as is (no re-encoding, so almost no CPU) in ~10 s pieces. Pieces end at keyframes, so their length varies a little. |
| `live/segments.jsonl` | One line per piece: its start and end on the **stream timeline** (seconds from the first recorded frame) and which recorder run it came from. |
| `live/audio.pcm` | The audio as 16 kHz mono 16-bit, exactly aligned with the stream timeline (sample *i* is at *i*/16000 s; gaps are silence). Transcription and audio signals read this. |
| `live/session.json` | Status, title, channel, recorded time, reconnect gaps, disk use, why it ended. |

## Verified

Recorded on a real YouTube live stream (2026-11-24): 3 minutes in 19 segments, 1080p H.264 + AAC (YouTube live sends video and audio as separate streams; buckclips records both), no timeline jumps, audio aligned to the sample, ~15 MB per minute.

## Dropped connections

If the connection drops, buckclips finds the stream again (live URLs expire, so it asks the platform for a fresh one) and continues the **same** timeline after a gap of the time it was offline. It gives up after `live.reconnect_timeout_s` (5 minutes) offline, and stops when the platform says the stream has ended.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `live.segment_s` | 10 | Length of the recorded pieces (seconds) |
| `live.max_disk_gb` | 20 | Disk cap per session; beyond it the oldest pieces are deleted (never the newest), with a warning |
| `live.reconnect_timeout_s` | 300 | Give up after this long unreachable |
| `live.rtmp_port` | 1935 | OBS mode port (always on 127.0.0.1) |

`--max-height` (or `ingest.max_height`) picks the highest resolution recorded; cookies settings (`ingest.cookies_*`) apply as for VODs. `--minutes` stops after that much stream time; it is checked as each piece finishes, so it can run a few seconds over.

## Rights

Record and clip only streams you own or have permission to use. Everything stays on your computer.
