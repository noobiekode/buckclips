# `buckclips.render`

**Job:** turn the ranked selection into edit plans, and edit plans into video files ([ADR 0004](../../../docs/decisions/0004-edit-plan-format.md), [ADR 0005](../../../docs/decisions/0005-ffmpeg-only-rendering.md), [ADR 0023](../../../docs/decisions/0023-render-v1.md)).

## Public interface

| Name | What it does |
|---|---|
| `PLAN` | Stage `plan`: `selection.json` → `plans/<id>.json` + `plans/index.json`. |
| `RENDER` | Stage `render`: plans + `ranges.json` → `clips/<id>/video.mp4` + `clips/index.json`. Skips clips whose render key is unchanged. |
| `render_plan(ws, settings, plan, range_file)` | Renders one plan (two FFmpeg runs: loudness measurement, then the render). |
| `motion_track(tools, proxy, start, end, w, h, ...)` | Crop keys following the action in a range of the proxy. |
| `speakers.speaker_track(tools, proxy, start, end, w, h, ...)` | Crop keys following whoever is talking, cutting on camera cuts and between speakers; None when no one is on camera. |
| `plan.retrack(root, settings, plan, follow)` | A clip's layout tracked again (`speaker` or `action`), for the clip editor. |
| `RenderError` | A plan reaches outside its media, or the media lacks video/audio. |

## Files

| File | Contents |
|---|---|
| `plan.py` | The `plan` stage: layout choice (fit for long clips, crop for shorts), crop tracking (`render.short_crop`), caption words, provenance. |
| `speakers.py` | Speaker tracking (ADR 0037): camera cuts from scene scores, faces linked into tracks per scene, face-aligned mouth movement during speech, calm shots, hard-cut keys. |
| `reframe.py` | Motion-crop tracking: motion columns → median target → calm camera path (dead zone, 1 s commit, speed cap) → simplified keys. |
| `graph.py` | Pure functions: output size, `sendcmd` ramp scripts, the `-filter_complex` string, loudnorm parsing. Unit-testable without FFmpeg. |
| `romanize.py` | Hinglish romanization for Indic-script captions: the `package`-model prompt and schema, plus the rule-based Devanagari fallback (schwa deletion, Hinglish spellings). |
| `captions.py` | Words → pages → ASS events; caption styles (`STYLES`); bundled font directory. |
| `stage.py` | The `render` stage and `render_plan`. |

## Rules

- Rendering is one FFmpeg filtergraph per clip; no Python frame loops (ADR 0005).
- Moving crops are `sendcmd` change points that set `crop`'s `x` to linear ramps in `t`; sendcmd arguments must not contain `,` or `;`. Two crop keys at the same time are a hard cut, never a ramp.
- Every path in a filter goes through `buckclips.media.escape_filter_value`.
- Outputs are written to `*.partial.mp4` and renamed, so a cancelled render never leaves a broken `video.mp4`.
- Captions (`captions.py`, ADR 0024): one ASS event per word with the page visible; transcript text is sanitised so it can't inject ASS tags; fonts come from `assets/fonts/` via `fontsdir`.
