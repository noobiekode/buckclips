# `buckclips.models`

**Job:** define the shape of every file buckclips writes. The models *are* the format documentation; if a JSON file in a workspace looks surprising, the model here explains it.

## Public interface

| Model | File | Purpose |
|---|---|---|
| `Artifact` | n/a | Base class for top-level artifact files; carries `schema_version` |
| `TimeRange` | n/a | Half-open `[start, end)` in source seconds; `duration`, `overlap()` |
| `Manifest`, `StageRecord`, `StageStatus` | `manifest.json` | Per-stage status, cache key, timings, warnings |
| `MediaInfo`, `VideoStream`, `AudioStream` | inside `source.json` | ffprobe facts; `main_audio()` skips commentary/dub tracks |
| `Packages`, `ClipPackage` | `package.json` | Title, caption, hashtags and thumbnail per clip, with a key that skips rework |
| `FacecamInfo`, `Box` | `facecam.json` | The detected (or `--facecam`) webcam overlay; `Box` is a rectangle in frame fractions |
| `EditPlan`, `Layout`, `CropKey`, `CaptionPlan`, `AudioPlan` | `plans/<id>.json` | One clip: segments in source time, layout, caption words, loudness, provenance (ADR 0004, 0023) |
| `PlanIndex` | `plans/index.json` | Plans written by the `plan` stage, best first |
| `RenderSources`, `RangeFile` | `ranges.json` | File and offset each plan renders from (`source_t = file_t + offset`) |
| `RenderedClips`, `RenderedClip` | `clips/index.json` | Rendered videos with size, encoder and render key |

## Rules

- Every top-level artifact subclasses `Artifact` and is created with `Model.new(...)`, which fills in the current `schema_version`.
- **Changing an artifact incompatibly:** bump that model's `SCHEMA_VERSION`. Old files then fail validation, and the runner treats the stage as not cached, so it re-runs.
- Times are always **seconds as floats on the source timeline**. Never frame indices: OBS and Twitch captures are often variable frame rate.
- `extra="forbid"` everywhere: unknown fields are errors, not silently dropped data.
