# `buckclips.pipeline`

**Job:** run stages over a project workspace, re-running only what changed. Both the CLI and the server use this module; neither has its own orchestration (ADR 0003).

## Public interface

```python
from buckclips.pipeline import Workspace, Stage, StageContext, run_pipeline, write_model

ws = Workspace.open_or_create(Path("buckclips-projects/my-vod-1a2b3c4d"), source=url)
records = run_pipeline(ws, settings, STAGES, force={"render"}, progress=print)
```

| Name | What it does |
|---|---|
| `Workspace` | A project directory. `path(rel)` resolves artifact paths and refuses ones that escape the workspace. Also loads and saves `manifest.json`. |
| `make_project_id(source, title)` | A stable, filesystem-safe id: a slug plus 8 hex characters of a hash. |
| `Stage` | Declares `name`, `run`, `inputs`, `outputs`, `config_sections` and `version`. |
| `StageContext` | Passed to `run`. Provides `workspace`, `settings`, `progress(fraction, message)`, `warn(msg)`, `mark_partial(reason)` and `retry_next_run()` (run again next time, for output that had to do without something temporary). |
| `run_pipeline(...)` | Runs stages in order, with caching, progress events and failure bookkeeping. Raises `PipelineError`. |
| `ProgressEvent` / `ProgressKind` | Typed progress updates for front-ends. |
| `write_model`, `read_model`, `write_json_atomic` | Atomic artifact I/O. |

## How caching works

A stage is skipped when all of the following hold:

1. Its last status was `done` or `partial`.
2. Every declared output exists.
3. Its **cache key** is unchanged.

The key is a SHA-256 hash of:

- the stage name and `version`;
- the JSON dump of the settings sections listed in `config_sections`;
- a fingerprint of every input path. Files up to 64 MB get a content hash; larger media files get size plus mtime; directories get a recursive listing.

So changing a caption style re-renders, but doesn't re-transcribe.

## Failure behaviour

- An exception inside a stage is recorded in the manifest as `failed`, together with the error and any warnings. The runner then raises `PipelineError`.
- Earlier stage outputs stay valid.
- A stage that returns without writing its declared outputs counts as failed.
