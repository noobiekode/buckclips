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

CI runs all of the above (except slow tests) on Linux, macOS and Windows, with Python 3.11 and 3.12.

For UI work, run the API and the Next.js dev server side by side:

```bash
uv run buckclips serve --no-open --dev-origin http://localhost:3000
cd web && NEXT_PUBLIC_API_BASE=http://127.0.0.1:8765 pnpm dev
```

## Forks and branches

You don't need write access: work in your own fork and open a pull request from it.

```bash
# once: fork on GitHub, then
git clone https://github.com/<you>/buckclips && cd buckclips
git remote add upstream https://github.com/noobiekode/buckclips

# for each change
git fetch upstream
git switch -c fix/<topic> upstream/main
# ...commit...
git push -u origin fix/<topic>     # then open a pull request against noobiekode/buckclips:main
```

- Name the branch `feat/<topic>`, `fix/<topic>`, `docs/<topic>` or `chore/<topic>`.
- If `main` moves on while your PR is open, `git fetch upstream && git rebase upstream/main`, then `git push --force-with-lease`. That's fine on your own branch.
- Turn on **Allow edits by maintainers** on the PR, so small fixes can be pushed to it instead of going back and forth.

`main` is protected. Every change, including the maintainer's, goes through a pull request. A PR merges when:
- the CI checks pass (lint, the web build, and the tests on Linux, macOS and Windows);
- every review conversation is resolved;
- the maintainer has reviewed it (CODEOWNERS asks for that automatically).

A first-time contributor's CI run starts once the maintainer approves it; that's GitHub's protection against abuse, not a judgement on the PR. Contributors' PRs are usually squash-merged, so the PR title becomes the commit message: write it as a Conventional Commit. The branch is deleted after the merge.

Releases are tags on `main` (`v0.1.0`, `v0.2.0`…), not branches.

## Commits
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
