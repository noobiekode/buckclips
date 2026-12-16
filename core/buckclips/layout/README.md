# `buckclips.layout`

**Job:** find the streamer's facecam overlay, once per source ([ADR 0025](../../../docs/decisions/0025-facecam-layouts.md)). The `plan` stage uses the result to choose stacked/inset/crop per clip.

## Public interface

| Name | What it does |
|---|---|
| `LAYOUT` | Stage `layout`: proxy → `facecam.json` + `facecam_debug.jpg`. |
| `set_facecam_override(root, value)` | Records `--facecam` (`x,y,w,h` fractions or pixels, `none`, `auto`) in `inputs/facecam_override.json`. |
| `parse_facecam_arg(value, w, h)` | Parses that value. |
| `facecam.detect_facecam(frames, detector)` | The detection itself, on BGR frames; returns a `Detection` and faces per frame. |
| `facecam.FaceDetector` | Protocol (`detect(frame) -> list[Face]`); `YuNetDetector` is the default, tests inject fakes. |

## How detection works

1. Faces (YuNet) in 24 frames sampled across the stream; overlay-sized faces only (3–35 % of the height).
2. The face that recurs in one place most often, skipping still images (logos, avatars): a webcam is never pixel-identical between samples.
3. The cam outline grows from the face over "room" pixels: changing a little between samples, unlike gameplay (changes a lot) and graphics (never change). The streamer's own moving head and shoulders are ignored while growing.

The YuNet model (MIT, OpenCV Zoo) is bundled in `assets/models/`.
