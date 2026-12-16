# 0023. Render v1: plan stage, motion crop with sendcmd ramps, audio-aligned staged ranges, two-pass loudness

- Status: accepted
- Date: 2026-11-23
- Related: 0004, 0005, 0007, 0009

## Context

Milestone A7 turns the ranked selection into video files. ADRs 0004, 0005 and 0007 fix the overall shape: edit plans in source time, one FFmpeg filtergraph per clip, and staged downloads for long sources. Several details were left open:

- Which stage writes the plans, and how hand edits survive re-runs.
- How a 9:16 window follows the action without a Python frame loop.
- How to know where a staged range download really starts. yt-dlp cuts ranges at keyframes with stream copy, so the first frame can be several seconds before the requested time, and nothing reliable reports by how much.
- How to normalise loudness without volume pumping.
- How to avoid re-rendering every clip after a one-clip edit.

## Decision

**Stages.** After `detect.rank` the pipeline runs three stages:

| Stage | Writes | Notes |
|---|---|---|
| `plan` | `plans/<id>.json`, `plans/index.json` | One plan per selected candidate. Its cache key holds only the render settings that change plans (crop mode, crop tuning, loudness), so changing the encoder never regenerates, and so overwrites, hand-edited plans. |
| `ingest.ranges` | `ranges.json` (+ `media/ranges/*` when staged) | Maps each plan to a file and an offset (`source_t = file_t + offset`). Its input is the `plans/` folder, so a hand edit reaching past the downloaded padding triggers a fetch. |
| `render` | `clips/<id>/video.mp4`, `clips/index.json` | One render key per clip (plan, range entry, render settings, encoder, FFmpeg version); unchanged clips are not re-rendered. |

`buckclips render <project | plan file>` re-runs `ingest.ranges` and `render` after hand edits.

**Output size.** The shorter output side is `min(render.max_height, source height)`. A 1080p source gives 1920×1080 long clips and 1080×1920 shorts (upscaled from a 608 px wide crop, which is the platform standard); a 720p source is never inflated. The frame rate is the source's, capped at `render.max_fps`, made constant with `fps`.

**Motion crop.** Long clips are letterboxed (`fit`). Shorts are a full-height 9:16 window (`crop`) whose centre follows a track computed from the analysis proxy at 4 fps:

1. Per frame, the weighted *median* column of absolute frame difference, after removing the frame's typical column (so camera pans and grain don't count). The median resists a single moving HUD element.
2. A 2 s rolling median.
3. A virtual camera: it holds inside `render.crop_dead_zone`, commits to a pan only after the target has stayed outside for 1 s, pans at most `render.crop_max_speed`, and stops when nearly centred.
4. Ramer-Douglas-Peucker simplification to a few keys.

The renderer turns consecutive keys into `sendcmd` commands that set the crop's `x` to a **linear ramp expression in `t`**. `crop` evaluates `x` per frame, so pans are smooth while only change points reach FFmpeg. A track that never moves needs no `sendcmd`. `render.short_crop = "center"` disables tracking. Facecam-aware layouts are A9.

**Inputs and cuts.** Each segment is its own FFmpeg input opened with input-side `-ss`/`-t`: fast on multi-hour sources, and frame-accurate because we re-encode.

**Staged range alignment.** After downloading a range (padded by `ingest.range_padding_s`), 12 s of its audio is cross-correlated (FFT, energy-normalised) against the 16 kHz analysis audio within ±20 s of the requested start. A peak above 0.5 gives the exact offset. Otherwise the requested start is used, `aligned` is false and the stage warns.

**Loudness.** Two passes over the same inputs: an audio-only pass measures with `loudnorm`, then the render applies the measured values with `linear=true`, which is one constant gain and so no pumping. Targets are −14 LUFS, −1 dBTP, LRA 11 (YouTube/TikTok/Instagram). Silent clips (measured below −70 LUFS) are left alone rather than amplified.

**Captions.** Plans already carry the clip's transcript words in source time. Burning them in is A8.

## Alternatives considered

- **Per-frame crop values** (a Python loop, or one `sendcmd` line per frame): violates ADR 0005, and produces huge command files.
- **Piecewise expression inlined in the crop filter:** grows without bound with the number of keys and is hard to escape; `sendcmd` ramps stay small and readable.
- **Trusting yt-dlp's range start** or **`force_keyframes_at_cuts`:** the first is off by up to a keyframe interval; the second re-encodes the download, which is slow and still loses the exact offset.
- **Single-pass (dynamic) `loudnorm`:** audibly pumps on gameplay audio. The measuring pass decodes audio only and costs about a second per clip.
- **Re-rendering everything on any change:** simple, but an edit to one clip of ten would cost minutes.

## Consequences

- Plans are user-editable. They are regenerated only when the selection, transcript or plan-relevant settings change; the docs say so.
- Changing render settings (encoder, quality, size) re-renders every clip, as it should.
- A moving streamer in a facecam overlay can attract the motion crop until A9 detects facecams.
