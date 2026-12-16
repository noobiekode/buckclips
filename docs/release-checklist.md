# Release checklist

Work through this before tagging a release. Items marked **(v0.1)** only apply to the first public release.

## Before the first public release (v0.1)

- [ ] **(v0.1)** Replace the placeholder contact address in [`CODE_OF_CONDUCT.md`](../CODE_OF_CONDUCT.md) (`conduct@buckclips.dev`, marked `TODO(maintainer)`) with the dedicated project email.
- [ ] **(v0.1)** Enable GitHub private vulnerability reporting (referenced by [`SECURITY.md`](../SECURITY.md)).
- [x] **(v0.1)** Quickstart verified from a fresh clone on macOS (2026-11-23): `uv sync` took ~4.5 min, `doctor` all `ok` except the expected missing-key warning, and a keyless run produced clips and a gallery. Still to do on a truly clean Mac (no Homebrew tools yet): time `brew install uv ffmpeg-full deno` and the first-run model download.
- [ ] **(v0.1)** Record the demo GIF from footage you own (never third-party streams).
- [ ] **(v0.1)** Decide the public repository name/URL used in the README clone command.

## Every release

- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy core cli server tests && uv run pytest --run-slow` pass.
- [ ] `cd web && pnpm install --frozen-lockfile && pnpm build` passes, and the built UI is copied into the wheel (`buckclips serve --build-ui`, then build `server/`).
- [ ] `docker compose up` builds and `http://localhost:8765` works; one upload → clips run inside the container.
- [ ] `buckclips mcp` lists its tools from an MCP client.
- [ ] **The private hosted edition is not in the repository:** `git ls-files cloud` prints nothing (ADR 0029).
- [ ] `buckclips doctor` is all `ok` on a clean macOS machine (including `captions (libass)` after `brew install ffmpeg-full`).
- [ ] `docs/configuration.md` is regenerated (`uv run python scripts/gen_config_docs.py`) and has no diff.
- [ ] No secrets in the repository: `git ls-files | xargs grep -nE 'sk-ant-|sk-proj-|gsk_|AIza'` finds nothing, and `.env` is untracked.
- [ ] `grep -rn "TODO(maintainer)\|TODO(v0" .` shows nothing that blocks this release.
- [ ] `CHANGELOG.md`: move *Unreleased* to the new version with today's date.
- [ ] Version bumped in `core/pyproject.toml`, `cli/pyproject.toml` and `server/pyproject.toml` (`buckclips.__version__` reads it from package metadata).
