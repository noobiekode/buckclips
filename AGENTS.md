# Guidance for AI coding agents

This file is for AI coding agents (Claude Code, Codex, Cursor, …) working on buckclips. Humans should start with [CONTRIBUTING.md](CONTRIBUTING.md). `CLAUDE.md` points here.

## What this project is

buckclips is an open-source, local-first AI clipper for gaming streams, podcasts and other long videos (gaming first). Its core is a Python library (`core/buckclips`), with a Typer CLI (`cli/buckclips_cli`), a FastAPI server with a job queue (`server/buckclips_server`) and a Next.js static UI (`web/`) on top. A private hosted edition lives in `cloud/`, its own git repository, ignored here (ADR 0029): never add it to this repository or reference its code from open packages. The design rationale is in [`docs/ANALYSIS.md`](docs/ANALYSIS.md) and the ADRs in [`docs/decisions/`](docs/decisions/).

## Architecture in five rules

1. **The pipeline is a set of stages over JSON artifacts** (ADR 0003).
   - A stage is a function registered in `buckclips.pipeline`.
   - It reads artifacts from the project workspace and writes exactly one artifact.
   - Artifacts are Pydantic models in `buckclips.models`.
   - Never pass state between stages any other way.
2. **The CLI and the server never contain pipeline logic.** They call `buckclips.pipeline.run_pipeline()` or individual stage functions.
3. **Every clip is an `EditPlan`** (ADR 0004).
   - Times are in seconds on the source timeline.
   - Rendering is `EditPlan → one FFmpeg command` (ADR 0005). No Python frame loops.
4. **LLMs are called only through `buckclips.providers`, by role** (`bulk`, `rank`, `vision`, `package`).
   - Never hardcode a model name in code; defaults live in `core/buckclips/defaults.toml`.
   - Every call needs a Pydantic response schema and a cost estimate (ADRs 0002, 0009).
   - LLMs choose from options we give them, such as line IDs or enums. They never invent timestamps.
5. **Optional things stay optional.** Chat, Twitch credentials, face detection and LLM keys may all be missing, and the pipeline must degrade gracefully and say why.

## Commands

```bash
uv sync                                  # install workspace + dev tools
uv run pytest                            # fast tests
uv run pytest --run-slow                 # + model/network tests
uv run ruff check . && uv run ruff format --check .
uv run mypy core cli server
cd web && pnpm build                    # web UI (static export to web/out)
uv run buckclips serve                   # local web app on 127.0.0.1:8765
uv run buckclips doctor                  # environment check
```

## Conventions

- Python 3.11+, full type hints, `mypy --strict` clean.
- Docstrings on public functions and classes say what it does, plus Args / Returns / Raises.
- **Comments explain why, not what.** Comment every FFmpeg filter chain and every piece of scoring math.
- Paths use `pathlib`. Subprocesses use argument lists, never `shell=True`.
- Anything that goes into an FFmpeg filter must pass through `buckclips.media.escape`.
- Write files atomically (`buckclips.pipeline.io.write_json_atomic`).
- Never log API keys or write them to files. Keys saved from the UI live only in the OS keychain (`buckclips.apikeys`); environment variables and `.env` still win. Settings dumps go through redaction.
- Tests:
  - Unit tests use synthetic numpy data or tiny generated media (`buckclips.testing.synth`).
  - Never add copyrighted media to the repo.
  - Mark tests needing models or network with `@pytest.mark.slow`.
- **Docs are part of done.** Update in the same commit:
  - the module README;
  - the relevant `docs/*.md`;
  - `CHANGELOG.md`;
  - an ADR for significant decisions.
- Commits follow Conventional Commits: `feat(signals): …`.

## Don'ts

- Never copy code from other projects into this repository. All code is written here (ADR 0006).
- Don't add GPL/AGPL Python dependencies (for example `ultralytics`).
- Don't add cloud-only or hosted-product code to core (users, billing, auth). Use the plugin entry points (ADR 0010).
- Don't send `temperature`/`top_p` unless the config sets them; some models reject them.

## Where things are

| You want to… | Look at |
|---|---|
| Add a pipeline stage | `docs/extending.md`, `core/buckclips/pipeline/` |
| Add a highlight signal | `docs/extending.md`, `core/buckclips/signals/` |
| Change scoring | `docs/highlight-detection.md`, `core/buckclips/detect/` |
| Add an API endpoint | `server/buckclips_server/app.py` (views in `projects.py`, jobs in `jobs.py`/`worker.py`); keep pipeline logic in `buckclips.actions` |
| Change the web UI | `web/app/`, `web/components/`, `web/lib/api.ts` (types mirror the API) |
| Change settings | `core/buckclips/config.py`, `core/buckclips/defaults.toml`, then regenerate `docs/configuration.md` |
