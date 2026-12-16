# 0003. Run the pipeline as stages over JSON artifacts in a project workspace

- Status: accepted
- Date: 2026-11-19

## Context

Long VODs take a long time to process, and users tweak settings and re-run often. Every stage must be re-runnable on its own, and we must not redo expensive work (downloading, transcription) when only a caption style changed.

Two copies of a pipeline, one in the CLI and one in a worker, drift apart.

## Decision

- Each source gets a **project workspace** directory: `<workspace_root>/<project_id>/`.
- Every stage is a function `run(ctx: StageContext) -> Artifact`, registered in `buckclips.pipeline`.
- A stage declares:
  - its name;
  - the artifacts it reads;
  - the artifact it writes;
  - the config sections it depends on.
- Artifacts are Pydantic models (in `buckclips.models`) serialised to JSON. Large binary outputs (media, audio, frames) sit next to them and are referenced by relative path.
- `manifest.json` records, for every stage:
  - status;
  - start and end times;
  - a **cache key**: a hash of input artifact hashes, the relevant config sections and the stage version;
  - error information.

  A stage is skipped when its cache key is unchanged and its output exists.
- **The CLI and the server worker both call `buckclips.pipeline.run_pipeline()`.** Progress is reported through a callback receiving typed `ProgressEvent`s.
- Each stage writes to its own files, so a cancelled or failed run never corrupts finished stages. Writes are atomic (write to a temporary file, then `os.replace`).

## Alternatives considered

- **A workflow engine** (Prefect, Dagster). Too heavy for a local tool.
- **A single SQLite database for everything.** It hides artifacts from users and makes "just edit the JSON" impossible.
- **Make-style timestamps instead of hashes.** Unreliable with config changes.

## Consequences

- Artifact models are a public contract and are versioned (`schema_version`).
- Breaking changes need a migration or a cache miss.
- Disk usage is visible and easy to clean (`buckclips clean`).
