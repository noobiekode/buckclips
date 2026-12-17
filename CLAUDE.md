# CLAUDE.md

Read [AGENTS.md](AGENTS.md) first. It is the single source of guidance for AI agents on this repo: architecture rules, commands, conventions and don'ts.

## Architecture notes (kept current as the code grows)

- **Workspace:** a uv workspace with two members.
  - `core/` is the distribution `buckclips-core`, imported as `buckclips`.
  - `cli/` is the distribution `buckclips`, imported as `buckclips_cli`, and provides the `buckclips` script.
- **Decisions:** `docs/decisions/0001–0019`.
  - The most load-bearing are 0003 (stages and artifacts), 0004 (edit plan), 0005 (FFmpeg render), 0009 (cost cap) and 0019 (FFmpeg needs libass; Homebrew's `ffmpeg` lacks it, while `ffmpeg-full` is keg-only at `/opt/homebrew/opt/ffmpeg-full/bin`).
- **Milestones:** see the roadmap in `docs/ANALYSIS.md` §4 and `docs/ROADMAP.md`. Current progress is in `CHANGELOG.md` under *Unreleased*.
- **Dev machine notes:** develop with `uv sync --python 3.12`. Homebrew's Python 3.15 lacks wheels for several media/ML packages.
