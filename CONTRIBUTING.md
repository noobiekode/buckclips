# Contributing to buckclips

Thanks for helping! This guide gets you from clone to merged PR.

## Dev setup

Requirements: [uv](https://docs.astral.sh/uv/), FFmpeg ≥ 6 **with libass** (on macOS: `brew install ffmpeg-full`), and Git.

```bash
git clone https://github.com/noobiekode/buckclips && cd buckclips
uv sync                      # creates .venv with core + cli + dev tools
uv run buckclips --version
```

Optional extras:

- On Apple Silicon, `uv sync` installs mlx-whisper automatically.
- `uv sync --extra cuda`: faster-whisper.

## Project layout

```
core/buckclips/   library (every module has a README.md)
cli/buckclips_cli Typer CLI, a thin layer over core
server/           FastAPI app, job queue and MCP server (`buckclips serve`, `buckclips mcp`)
web/              Next.js static UI (pnpm)
tests/            pytest suite
docs/             user + developer docs; docs/decisions/ holds ADRs
examples/         library usage examples
```

Read [docs/architecture.md](docs/architecture.md) before larger changes.

## Running checks

```bash
uv run pytest                 # fast tests (no network, no models)
uv run pytest --run-slow      # + tests that need models/network
uv run ruff check . && uv run ruff format --check .
uv run mypy core cli server tests
cd web && pnpm install && pnpm build   # the web UI
```

CI runs all of the above (except slow tests) on Linux and macOS.

For UI work, run the API and the Next.js dev server side by side:

```bash
uv run buckclips serve --no-open --dev-origin http://localhost:3000
cd web && NEXT_PUBLIC_API_BASE=http://127.0.0.1:8765 pnpm dev
```

## Branches and commits

- Branch from `main`: `feat/<topic>`, `fix/<topic>`, `docs/<topic>`, `chore/<topic>`.
- Use [Conventional Commits](https://www.conventionalcommits.org/): `feat(detect): add chat lag estimation`, `fix(render): escape colons in font paths`.
- Keep commits small and working. Tests and docs change **in the same commit** as the code.

## Pull requests

1. Open an issue first for anything bigger than a bug fix, so we can agree on the approach.
2. Make sure checks pass locally.
3. Update docs: a feature is not done until its docs are written. Add a line to `CHANGELOG.md` under *Unreleased*.
4. For significant design decisions, add an ADR in `docs/decisions/` (copy `0000-template.md`).
5. Fill in the PR template and link the issue.

## Ground rules

- **No copied code** from other projects. See [ADR 0006](docs/decisions/0006-original-code-and-licensing-policy.md).
- **Permissive dependencies only.** No GPL or AGPL Python dependencies.
- **Never commit media you don't have rights to.** Tests use synthetic media ([ADR 0015](docs/decisions/0015-test-media.md)).
- **Never commit secrets.** Keys go in `.env` (git-ignored).

By contributing you agree your contributions are licensed under the MIT License, and you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
