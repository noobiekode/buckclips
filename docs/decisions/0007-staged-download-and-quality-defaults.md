# 0007. Use staged downloads for long sources and render at up to 1080p60

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q3

## Context

A 6-hour 1080p60 VOD is 10–20 GB. Analysis (transcription, signals, facecam detection, vision stills) needs only audio plus a small video proxy. Rendering needs full quality, but only for the chosen ranges.

yt-dlp's ranged downloads input-seek with stream copy, so they snap to keyframes and can't be cancelled through hooks.

## Decision

- Setting `ingest.download_mode`, with three values:
  - `auto` (default): `staged` for sources longer than `ingest.staged_threshold_min` (default **45 min**), `full` otherwise.
  - `full`: download once at the render quality. The analysis proxy is derived from it locally.
  - `staged`: four steps:
    1. probe metadata;
    2. download **audio + a ≤480p proxy** for analysis;
    3. after detection, download **only the selected ranges**, padded by ±10 s, at render quality;
    4. make the precise cut in our own FFmpeg step.
- Render quality defaults:
  - `render.max_height = 1080`;
  - `render.max_fps = 60`, keeping the source frame rate up to the cap;
  - H.264 preferred at download time, because it decodes cheaply everywhere.
- Downloads run in a child process, so cancelling kills them.
- Local files skip downloading. The proxy is generated from the file, and ranges read the original directly.

## Alternatives considered

- **Always download in full.** Simple, but it wastes 10+ GB and hours on long VODs.
- **Always staged.** Slower for short videos, and more requests to the platform.

## Consequences

- The pipeline has two ingest stages: `ingest.analysis` before detection and `ingest.ranges` after it.
- Re-rendering an edited clip that extends past the downloaded padding triggers a small extra fetch.
