# 0025. Facecam detection and stacked/inset 9:16 layouts

- Status: accepted
- Date: 2026-11-23
- Related: 0004, 0005, 0018 (amended), 0023, 0024

## Context

Most gaming streams composite the streamer's webcam over the game. A plain 9:16 crop either loses the streamer or shows a sliver of the cam. The standard short for this content is **stacked**: the face on top, gameplay below. We need to find the cam reliably on real streams, including:

- borderless cams (GTA test stream) and bordered ones (Phantom Blade test stream);
- scene changes: a "just chatting" scene with a full-screen camera, then gameplay with an overlay;
- still faces that aren't the streamer: channel logos, chat avatars, emotes, cutscene faces.

## Decision

**Stage `layout`** runs once per source on the analysis proxy and writes `facecam.json` plus `facecam_debug.jpg` (faces green, cam box yellow):

1. Sample 24 frames across the stream (skipping intro/outro and near-black frames) and find faces with **YuNet** (ADR 0018).
2. Keep faces 3–35 % of the frame height (bigger = a full-screen camera, not an overlay) and pick the one that recurs in the same place in the most samples.
3. **Reject still images:** a face whose pixels are identical across samples is a logo or avatar. A webcam is never perfectly still.
4. **Outline the cam** by growing a rectangle from the face over pixels that barely change between samples (the room behind the streamer), excluding the streamer's own moving head and shoulders, near-black pixels (dark games are "static" too) and perfectly still pixels (graphics). Samples are minutes apart, so gameplay changes completely while the room doesn't. Border lines are only a fallback, because lines in the room stop a border scan too early. Edges within 6 % of the frame are snapped to it.

**Plan stage** chooses per clip (`render.short_layout`: `auto` | `stacked` | `inset` | `crop`):

- `stacked`: cam band on top (`render.cam_share`, 35 % of the height), gameplay below; captions sit on the seam.
- `inset`: full-height gameplay with the cam overlaid near the top (46 % of the width, 4:3).
- Each clip is **checked**: if no face is in the cam box in 3 frames of that clip (e.g. a "just chatting" scene), the clip falls back to `crop`.
- The shown part of the cam is cropped **around the face** (head and shoulders, eyes ~40 % down) at the cam area's aspect and inside the box. A box that's slightly too generous never shows what's next to the cam.
- The gameplay crop's motion tracking ignores the cam region, and the crop is kept off the overlay when it fits, so the cam never appears twice.

**Override:** `--facecam x,y,w,h` (fractions or source pixels) on `run` and `render`, `--facecam none` to disable, `--facecam auto` to go back to detection. It's stored in `inputs/facecam_override.json`, so it's part of the cache key.

**Amends ADR 0018:** the YuNet model (232 KB, MIT) is **bundled** in `buckclips/assets/models/` instead of downloaded on first use: no network or checksum handling, and it works offline in the desktop app.

## Alternatives considered

- **Border lines as the main cue:** good for bordered overlays, but real cams sit in front of bookshelves and desks whose straight lines stop the scan early (measured on the GTA stream).
- **A vision-model call to find the cam:** accurate, but costs money on every source and needs a key; kept as a possible later fallback for low-confidence detections.
- **Per-frame face tracking for the cam crop:** smoother when the streamer leans, but a Python per-frame loop at render time (ADR 0005). The fixed head-and-shoulders crop has enough room.
- **Blurred-background fill for narrow cams:** common in other tools; deferred, as cropping around the face looked better on the test streams.

## Consequences

- Detection depends on the face detector. Masks, heavy filters, VTuber avatars and faceless streams get the plain crop. The debug image and `--facecam` make fixes quick.
- Small cams are upscaled a lot in the stacked band (a 480 px wide cam on 1080p becomes 1080 px). Sharpness is limited by the source.
- Measured on two real streams: the GTA cam's outline is exact; the Phantom Blade box runs slightly over a sponsor logo below the cam, which the face-anchored crop never shows.
