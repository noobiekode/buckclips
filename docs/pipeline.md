# Pipeline stages

> This page grows with each milestone. Each stage section lists its **inputs**, its **output artifact**, its **failure behaviour** and the **config sections** that affect its cache key.

Stage order for `buckclips run`:

| # | Stage | Output | Status |
|---|---|---|---|
| 1 | `ingest.probe` | `source.json` | planned (A2) |
| 2 | `ingest.analysis` | `media/audio.wav`, `media/proxy.mp4` | planned (A2) |
| 3 | `ingest.chat` | `chat.json` | planned (A2, A11) |
| 4 | `transcribe` | `transcript.json` | planned (A3) |
| 5 | `signals` | `signals/*.json`, `timeline.json` | planned (A4) |
| 6 | `detect` | `candidates.json`, `plans/*.json` | planned (A5–A6) |
| 7 | `ingest.ranges` | `media/ranges/*` | planned (A2/A7) |
| 8 | `layout` | updates plans with layout | planned (A9) |
| 9 | `render` | `clips/*/video.mp4` | planned (A7–A8) |
| 10 | `package` | `clips/*/metadata.json`, thumbnail | planned (A10) |

## General rules

- Artifacts are written atomically. A crash never leaves a half-written JSON file.
- A stage that fails records `status: failed` and an error message in `manifest.json`. Later stages don't run, and earlier results are kept.
- Optional inputs (chat, faces, LLM) never fail a run. The stage records a warning and continues.
