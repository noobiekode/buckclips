# 0039. Clip part of a video: only that part is analysed

- Status: accepted
- Date: 2026-12-17
- Related: 0003 (stages and artifacts), 0007 (staged download), 0023 (render v1, range files)

## Context

Streams run for hours, and the streamer often knows roughly where the good part was ("the second hour", "after the raid"). Analysing the whole stream to clip one part wastes the slowest step (transcription, about 4× real time) and AI spend on candidates nobody wants.

Every stage after ingest reads the analysis audio, the proxy, the transcript and the signals as starting at 0 s. Converting times in each of them (transcription, signals, detection, tracking, vision, thumbnails) would be many places to get wrong.

## Decision

- **Inside the project, the part is the video.** `ingest.from_s` / `ingest.to_s` (seconds of the original; 0 = start / end) are resolved in `ingest.probe` (`ingest/clip_range.py`). `SourceInfo` then describes just the part: `duration` is its length, chapters and "most replayed" are shifted into **project time** (0 = the part's start), `clip_range` keeps the part in source time and `full_duration` keeps the whole video's length. Every later stage works in project time unchanged.
- **Only the edges convert:**
  - `ingest.analysis` cuts the audio and proxy to the part for local files and short videos. For long videos (staged mode), it depends on the part's size:
    - A part up to `ingest.ranged_part_max` of the video (1.5 % by default) is downloaded on its own. FFmpeg cuts the audio and the proxy at the same requested times, so they share project time.
    - A bigger part comes with the whole low-res audio and video, and the part is cut locally.
    - Why: YouTube serves ranged downloads at about real time (a 3-minute part's audio and proxy in about 3 minutes; a 15-minute part took 460 s), while whole low-res files come at full speed but grow with the video and its bitrate: 48 s for a 106-minute podcast, 14 minutes for a 6-hour gameplay stream. 1.5 % picks the quicker way for both. (End-to-end test and Docker test, 2026-12-18.)
  - `ingest.chat` drops chat outside the part and shifts the rest.
  - Rendering reads the original at project time + `from_s`. For local files and full downloads, the range file's `offset` is `-from_s` (`MediaFiles.render_offset`). For staged downloads, clip ranges are requested in source time and aligned back to project time by audio, as before.
  - The app's "at" chip and the MCP tools show clip times in the original video's time. `edit_clip` takes them that way too.
- **Each part is its own project.** The project id includes the part (`youtube-abc-1-20-00-2-05-00-…`), so clipping another part doesn't replace the first part's clips.
- **Front ends:** `buckclips run --from 1:20:00 --to 2:05:00`; `from_time` / `to_time` on `POST /runs` and on the MCP tool `make_clips`; "Part of the video" on the Create page. Times can be `1:20:00`, `80:00`, `4800` or `1h20m`. A part must be at least 30 seconds long, and one that starts after the end of the video fails at probe, before anything is downloaded.
- `ingest.max_duration_min` applies to the part, so a short part of a long stream is allowed where the whole stream isn't.

## Consequences

- A 45-minute part of a 6-hour stream costs about what a 45-minute video does, in time, disk and AI.
- Tested on a 106-minute YouTube podcast clipped to 20:00–23:00: camera cuts in the proxy matched the audio-aligned full-quality ranges within 0.03 s, and ranged downloads requested at 20:03 and 20:37.5 landed exactly there.
- Changing the part makes a new project, so the earlier part's download and transcript aren't reused for the new part.
- Live clipping and Autopilot don't take a part: they always cover what's new.
