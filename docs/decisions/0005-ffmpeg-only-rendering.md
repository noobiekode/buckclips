# 0005. Render with one FFmpeg filtergraph per clip, using auto-detected encoders

- Status: accepted
- Date: 2026-11-19

## Context

Decoding frames in Python with OpenCV and piping them to FFmpeg is slow on a laptop, it forces 30 fps and it risks audio/video drift.

Gaming footage is often 60 fps. On Apple Silicon, VideoToolbox gives fast hardware encoding.

## Decision

- Every clip is rendered by **a single FFmpeg invocation** with a generated filtergraph. It does the following:
  - trim / concat of segments;
  - crop and scale;
  - stacked or inset composition;
  - ASS captions (libass);
  - `loudnorm`.
- Camera motion (moving crops) is applied with `sendcmd` files containing only the change points, never with a Python frame loop.
- Source frame rate is kept and capped at 60.
- Encoder choice is **probed**, not guessed:
  1. The candidate list (VideoToolbox, then NVENC, then libx264) is filtered by `ffmpeg -encoders`.
  2. Each candidate gets a one-second synthetic test encode.
  3. The first one that works is cached per machine and FFmpeg build. A probe that fails for transient reasons is not cached.
- Users can force an encoder (`render.encoder = "libx264"`).
- Filter values containing paths are escaped by one helper. Generated side files (`.ass`, `sendcmd`) get safe names inside the workspace.

## Alternatives considered

- **Python frame loop (OpenCV / PyAV).** Slow, drifts, forces a constant frame rate.
- **MoviePy.** It is the same frame loop underneath, plus heavy memory use.
- **Remotion / browser rendering.** Needs Node at render time, and its licence is restrictive.

## Consequences

- We need an FFmpeg build with libass and VideoToolbox/NVENC where available (see ADR 0019).
- Filtergraph builders must be heavily commented; they are hard to read.
