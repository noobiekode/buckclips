# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Project scaffold: uv workspace (`core/`, `cli/`), CI, community files, documentation skeleton.
- Architecture decision records 0001–0019 (`docs/decisions/`).
- Phase 1 design analysis (`docs/ANALYSIS.md`).
- `buckclips.config`: layered, typed settings (defaults.toml → user → project → env → overrides); `buckclips config show`.
- `buckclips.models`: artifact base class with schema versions, `TimeRange`, manifest and media-info models.
- `buckclips.pipeline`: workspace, stage contract, cached runner with progress events and atomic artifact I/O.
- `buckclips.media`: ffmpeg discovery preferring libass builds, ffprobe wrapper (rotation, VFR, secondary audio tracks), encoder probing (VideoToolbox → NVENC/QSV → x264), two-level filter escaping.
- `buckclips doctor`: checks Python, ffmpeg/filters/libass, encoder, yt-dlp, JS runtime, transcription backend and API keys, with fixes.
- Generated configuration reference (`docs/configuration.md`).
