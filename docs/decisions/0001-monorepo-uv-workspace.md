# 0001. Use a monorepo with a uv workspace

- Status: accepted
- Date: 2026-11-19

## Context

buckclips has four parts:

- a Python core library;
- a CLI;
- a server (planned);
- a web dashboard (planned).

They change together, especially while the data formats are young, so contributors need a single clone that "just works". The hosted product will live in a separate private repo and must depend on the open-source core, never the reverse.

## Decision

- One Git repo, with these top-level folders:
  - `core/` (Python distribution `buckclips-core`, import name `buckclips`)
  - `cli/` (distribution `buckclips`, import name `buckclips_cli`)
  - `server/` (later)
  - `web/` (later)
- Python packages are members of a **uv workspace**, and `uv.lock` is committed.
- The PyPI name `buckclips` is the CLI distribution, so `pip install buckclips` gives users the command. It depends on `buckclips-core`.
- Optional heavy dependencies are extras on `buckclips-core`:
  - `mlx` for mlx-whisper on Apple Silicon;
  - `cuda` for faster-whisper;
  - `faces` for face detection.

## Alternatives considered

- **Separate repos per part.** This means cross-repo PRs for every format change, which is too much friction this early.
- **A single Python package containing the CLI.** It would force CLI dependencies (Typer, Rich) on library users and on the server.
- **Poetry or pip-tools.** uv is much faster, manages Python versions itself and supports workspaces natively.

## Consequences

- Contributors need `uv`. The quickstart installs it.
- Core must never import from `cli`, `server` or `web`. A CI import check enforces this.
