# buckclips-core

The library behind [buckclips](../README.md). It ingests a stream or VOD, finds highlights from multiple signals, and renders clips from declarative edit plans.

Most people want the CLI (`pip install buckclips`). Install this package directly to embed the pipeline in your own code; see [`examples/`](../examples).

## Modules

| Module | Job |
|---|---|
| `buckclips.models` | Pydantic models for every artifact and the edit plan |
| `buckclips.config` | Layered settings (defaults → user → project → env → flags) |
| `buckclips.redact` | Removes API keys from artifacts, logs and errors (ADR 0020) |
| `buckclips.pipeline` | Workspace, stage registry, cache keys, runner, progress events |
| `buckclips.media` | ffmpeg/ffprobe discovery, probing, encoder detection, filter escaping |
| `buckclips.ingest` | Download sources (yt-dlp, local files) and chat logs |
| `buckclips.transcribe` | Speech-to-text backends with word timings |
| `buckclips.signals` | Per-signal time series (audio, motion, chat, transcript cues, …) |
| `buckclips.detect` | Fusion scoring, candidate spans, LLM rerank, vision review |
| `buckclips.layout` | Facecam detection and 9:16 layouts |
| `buckclips.render` | Selection → edit plans → one FFmpeg filtergraph per clip ([README](buckclips/render/README.md)); captions in A8 |
| `buckclips.package` | Titles, captions, hashtags, thumbnails |
| `buckclips.providers` | LiteLLM wrapper: roles, validation, cost metering |

Each module folder has its own `README.md` describing its public interface.
