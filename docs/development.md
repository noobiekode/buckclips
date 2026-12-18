# Development

How to run buckclips from source, test it and send changes. The contributing workflow (branches, commits, pull requests, ground rules) is in [CONTRIBUTING.md](https://github.com/noobiekode/buckclips/blob/main/CONTRIBUTING.md); AI coding agents should read [AGENTS.md](https://github.com/noobiekode/buckclips/blob/main/AGENTS.md).

## Requirements

- [uv](https://docs.astral.sh/uv/) and Python 3.12 (`uv sync --python 3.12`; very new Pythons may lack wheels for some media packages)
- FFmpeg 6 or newer **with libass** (`brew install ffmpeg-full` on macOS)
- Git
- For the web UI: Node.js and pnpm

## Layout

| Folder | Package | What it is |
|---|---|---|
| `core/` | `buckclips-core`, imported as `buckclips` | The engine: ingest, transcription, signals, detection, ranking, render, packaging, live |
| `cli/` | `buckclips`, imported as `buckclips_cli` | The `buckclips` command, a thin layer over core |
| `server/` | `buckclips_server` | The local web app's API, job queue and MCP server |
| `web/` | | The Next.js UI, built to static files |
| `tests/` | | pytest suite |
| `docs/` | | User and developer docs; `docs/decisions/` holds the ADRs |

Every module in `core/buckclips/` has its own README. Start with [architecture](architecture.md) and [pipeline](pipeline.md).

## Run from source

```bash
uv sync --python 3.12
uv run buckclips doctor
uv run buckclips run path/to/video.mp4        # the CLI
uv run buckclips serve                        # the web app; builds web/ the first time
uv run buckclips serve --build-ui             # rebuild the UI after changing web/
```

For UI work, run the API and the Next.js dev server side by side, so the UI reloads as you edit:

```bash
uv run buckclips serve --no-open --dev-origin http://localhost:3000
cd web && pnpm install && NEXT_PUBLIC_API_BASE=http://127.0.0.1:8765 pnpm dev
```

Run a single stage, or stop early, with `buckclips run --until <stage>`. Edit a plan in `plans/<id>.json` and `buckclips render <project>` re-renders only the changed clips.

## Tests and checks

```bash
uv run pytest                     # fast tests: no network, no models
uv run pytest --run-slow          # also the tests that need models or the network
uv run ruff check . && uv run ruff format --check .
uv run mypy core cli server tests
cd web && pnpm build              # the web UI
```

CI runs all of these (except slow tests) on Linux, macOS and Windows, with Python 3.11 and 3.12. Tests use synthetic media only ([ADR 0015](decisions/0015-test-media.md)).

## Extending

Signals, chat sources and transcribers are plugin entry points, and the server has seams for storage, the job store and auth. See [extending buckclips](extending.md).

## Before a pull request

- Tests and docs change in the same commit as the code.
- Add a line to `CHANGELOG.md` under *Unreleased*.
- Significant design decisions get an ADR in `docs/decisions/`.
- No code copied from other projects, and no GPL or AGPL dependencies ([ADR 0006](decisions/0006-original-code-and-licensing-policy.md)).
