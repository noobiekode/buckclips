# Live streams

> **Status:** live clipping steps L1–L3 ([ADR 0027](decisions/0027-live-clipping.md)): buckclips **records** a live stream and its chat **and makes clips while it runs**. "clip that!" (L4) and a best-of pass for the whole stream (L5) work too. All five steps of the live design are built.

## Record a YouTube or Twitch stream that's live now

```bash
uv run buckclips live https://www.twitch.tv/<channel>
uv run buckclips live "https://www.youtube.com/watch?v=<live-video-id>"
uv run buckclips live https://www.twitch.tv/<channel> --minutes 10   # stop after 10 minutes
uv run buckclips live <url> --language hi             # pin the spoken language
uv run buckclips live <url> --facecam 0,0.62,0.27,0.38   # the cam, as fractions (or none)
```

Press **Ctrl+C** to stop; the current segment is finished first. The status line shows recorded time, segments, disk use and reconnects.

## Record from OBS (any platform, or before you go live)

```bash
uv run buckclips live --obs
```

In OBS: **Settings → Stream → Service: Custom**, **Server:** `rtmp://127.0.0.1:1935/live`, **Stream Key:** `stream`, then Start Streaming. buckclips listens on this computer only (127.0.0.1); nothing on your network can connect. The session ends when OBS stops streaming. To stream to your platform and to buckclips at the same time, use an OBS multi-output plugin or a second output.

## Clips while the stream runs

Two kinds of clips appear in the terminal as they're ready:

- **Drafts (seconds after a moment).** When chat or the volume jumps far above *this stream's* last 5 minutes, buckclips marks a moment and, once the 15 seconds after it are recorded, makes a 40-second clip around it: captions, facecam layout (once found), a title and a thumbnail. No AI decides a draft, so it costs nothing beyond the title. Expect a draft about 30–60 seconds after the moment, depending on your machine.
- **Clips (every 5 minutes).** The newest 5 minutes (plus 1 minute of overlap, so nothing on a boundary is missed) go through the full pipeline: transcription, signals, AI ranking and frame review, then rendering. Up to 2 clips per window.

When a window covers a draft, the draft is marked **confirmed** if the AI picked an overlapping clip, otherwise **dropped** (kept on disk, just marked). When you stop, buckclips reviews the last stretch before exiting; press Ctrl+C again to skip that.

AI spend is capped at **$0.50 per hour of stream** (`live.max_usd_per_hour`), shared out per window. Clips render at draft quality while live (`live.quality`), which keeps the laptop usable. `--no-clips` only records.

Every clip is listed in `live/clips.json`; each lives in its own small project under `live/projects/<id>/` (the same layout as a VOD project, so `buckclips render` and `buckclips gallery` work on it).

## "Clip that!"

Saw something worth keeping? Press **Enter** in the `buckclips live` terminal: the last 60 seconds become a clip straight away (captions, layout, title, thumbnail), with no AI deciding. From another terminal:

```bash
uv run buckclips clip buckclips-projects/live-<channel>-<date>-<time>            # last 60 s
uv run buckclips clip buckclips-projects/live-<channel>-<date>-<time> --last 30
```

While the stream runs, the request goes to the running session (it shows up in its terminal); after the stream it's made directly. Manual clips (`m001`, `m002`…) are never dropped by an AI window. The length is `live.manual_clip_s`.

## When the stream is over: best of, and the gallery

```bash
uv run buckclips best-of buckclips-projects/live-<channel>-<date>-<time>
uv run buckclips gallery buckclips-projects/live-<channel>-<date>-<time> --serve --open
```

`best-of` ranks the **whole** stream together (not 5 minutes at a time) and renders its best clips at full quality, with the normal clip counts for its length and the per-run AI cap. It reuses the transcripts the 5-minute windows already made, so nothing is transcribed twice (a session recorded with `--no-clips` is transcribed once here). It's a separate command because it's heavy work for a laptop right after a stream; `buckclips live` reminds you of it at the end.

The session's gallery shows every clip made while live: **Your clips** (Enter / `buckclips clip`), **AI picks** (5-minute windows), then **Drafts** (confirmed first, dropped last, marked), with a link to the best-of page.

## Live chat

Chat is followed automatically for Twitch and YouTube links, because chat reactions are one of the best signals for a highlight:

- **Twitch:** Twitch's official chat, logged in anonymously (read-only, no account needed).
- **YouTube:** the live chat through yt-dlp. YouTube doesn't document this feed, so it may occasionally break; recording carries on without chat if it does.

`--no-chat` turns it off. In OBS mode, add the channel you stream to: `buckclips live --obs --chat https://www.twitch.tv/<you>`. Chatters' names are never stored, only a one-way hash to count distinct people.

## What gets recorded

Each session is a folder `buckclips-projects/live-<channel>-<date>-<time>/`:

| File | What |
|---|---|
| `live/segments/NNNNNN.ts` | The stream, copied as is (no re-encoding, so almost no CPU) in ~10 s pieces. Pieces end at keyframes, so their length varies a little. |
| `live/segments.jsonl` | One line per piece: its start and end on the **stream timeline** (seconds from the first recorded frame) and which recorder run it came from. |
| `live/audio.pcm` | The audio as 16 kHz mono 16-bit, exactly aligned with the stream timeline (sample *i* is at *i*/16000 s; gaps are silence). Transcription and audio signals read this. |
| `live/chat_raw.jsonl` | Chat messages with the wall-clock time each was sent, a hashed author, text, emote names and kind (message, paid, membership). |
| `live/clips.json` | Every clip made while live: draft or final, stream times, trigger, title, video, status (ready, confirmed, dropped, failed). |
| `live/projects/<id>/` | One small project per draft (`d001`…), manual clip (`m001`…) or 5-minute window (`w001`…), cut from the recording without re-encoding; `stretch.json` maps its file time to stream time. `best/` is the best-of project. |
| `gallery.html` | Every clip made while live, in one page (`buckclips gallery`). |
| `live/session.json` | Status, title, channel, recorded time, reconnect gaps, disk use, chat count, `wall_start` (the wall-clock time of stream time 0, which places chat on the timeline), why it ended. |

## Verified

Recorded on a real YouTube live stream (2026-11-24): 3 minutes in 19 segments, 1080p H.264 + AAC (YouTube live sends video and audio as separate streams; buckclips records both), no timeline jumps, audio aligned to the sample, ~15 MB per minute.

Recorded on a real Twitch live stream with chat (2026-11-24): 2 minutes in 13 segments, 1080p H.264 + AAC, no gaps; 344 chat messages from 204 chatters (channel and global emotes recognised), placed on the stream timeline. An earlier attempt hit a real internet outage, which led to the chat keep-alive and plain network messages.

## Dropped connections

If the connection drops, buckclips finds the stream again (live URLs expire, so it asks the platform for a fresh one) and continues the **same** timeline after a gap of the time it was offline. It gives up after `live.reconnect_timeout_s` (5 minutes) offline, and stops when the platform says the stream has ended.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `live.clip_while_live` | true | Make clips while recording (`--no-clips` for one session) |
| `live.fast_path` | true | Draft clips from chat/loudness spikes |
| `live.trigger_audio_z`, `live.trigger_chat_z` | 3.5, 3.0 | How far above the stream's normal a spike must be; chat also needs at least 8 messages in 10 s |
| `live.draft_before_s`, `live.draft_after_s` | 25, 15 | Draft length around the moment |
| `live.cooldown_s` | 45 | Minimum time between drafts |
| `live.window_minutes`, `live.overlap_s` | 5, 60 | Smart window length and overlap |
| `live.clips_per_window` | 2 | Clips per window |
| `live.max_usd_per_hour` | 0.50 | AI spend cap per hour of stream |
| `live.quality` | draft | Render quality while live |
| `live.manual_clip_s` | 60 | Length of a "clip that!" clip |
| `live.segment_s` | 10 | Length of the recorded pieces (seconds) |
| `live.max_disk_gb` | 20 | Disk cap per session; beyond it the oldest pieces are deleted (never the newest), with a warning |
| `live.reconnect_timeout_s` | 300 | Give up after this long unreachable |
| `live.rtmp_port` | 1935 | OBS mode port (always on 127.0.0.1) |

`--max-height` (or `ingest.max_height`) picks the highest resolution recorded; cookies settings (`ingest.cookies_*`) apply as for VODs. `--minutes` stops after that much stream time; it is checked as each piece finishes, so it can run a few seconds over.

## Rights

Record and clip only streams you own or have permission to use. Everything stays on your computer.

## Keeping up with the stream

Each window is transcribed without Whisper's temperature retries (`transcribe.retries`). On game noise the retries made a 5-minute window take 382 s instead of 81 s, and clipping fell behind the stream. Regular videos keep them on.
