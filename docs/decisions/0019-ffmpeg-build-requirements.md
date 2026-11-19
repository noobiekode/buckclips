# 0019. Require FFmpeg with libass, and detect and explain missing features

- Status: accepted
- Date: 2026-11-19

## Context

Captions are rendered with FFmpeg's `subtitles` filter, which needs libass (ADR 0005).

**Homebrew's default `ffmpeg` formula (9.x) is built without libass**, which we verified on an M1 Pro. The full-featured build is the keg-only `ffmpeg-full` formula, which is installed at `/opt/homebrew/opt/ffmpeg-full/bin` and is not on `PATH`.

## Decision

- **Binary lookup order:**
  1. `paths.ffmpeg` / `BUCKCLIPS_PATHS__FFMPEG`;
  2. known full builds (`/opt/homebrew/opt/ffmpeg-full/bin`, `/usr/local/opt/ffmpeg-full/bin`);
  3. `ffmpeg` on `PATH`.

  `ffprobe` is resolved next to the chosen `ffmpeg`.
- **`buckclips doctor` reports:**
  - the FFmpeg version;
  - the presence of the `subtitles`, `ebur128`, `loudnorm`, `scdet` and `sendcmd` filters;
  - the hardware encoders that work.

  It prints the exact fix for the platform, e.g. `brew install ffmpeg-full`.
- **If libass is missing at render time, the run doesn't fail.** It renders without burned-in captions and still writes the `.ass` and `.srt` sidecar files. A warning explains the fix.
- Minimum FFmpeg version: 6.0.

## Alternatives considered

- **Render captions as PNG overlays with Pillow.** Slower and less typographically capable; it reimplements libass.
- **Bundle an FFmpeg binary.** Licence and size burden; deferred to the Docker image.

## Consequences

- The quickstart for macOS says `brew install ffmpeg-full`.
