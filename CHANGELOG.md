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
- `buckclips.ingest`: `ingest.probe`, `ingest.analysis`, `ingest.chat` stages; yt-dlp downloads in a killable child process; full / staged / local download modes; 16 kHz audio and low-res proxy derivation; friendly errors for playlists, live/processing VODs, bot checks.
- Chat import from buckclips JSONL, TwitchDownloader JSON and yt-dlp YouTube `live_chat.json`; YouTube chat fetched automatically; `buckclips.chat_sources` plugin entry point with failure isolation.
- `buckclips ingest <url-or-file> [--chat FILE]` command with live progress.
- `buckclips.transcribe`: mlx-whisper, faster-whisper and hosted-API (LiteLLM) backends plus a `buckclips.transcribers` plugin entry point; silence-aligned chunking with per-chunk checkpoints (resume after interruption); language pinning; hallucination filtering and word-timing repair.
- `buckclips.signals`: `signals` stage computing `audio.loudness`, `audio.onset`, `audio.voice` (speech-gated), `video.motion`, `video.cuts`, `video.static` (penalty), `transcript.cues` (TOML lexicons per language), `chat.velocity` (exact distinct chatters), `chat.hype` (per-category reaction events) and `external.heatmap`; `buckclips.signals` plugin entry point with failure isolation.
- `buckclips.detect`: `detect.candidates` stage with rolling robust z-score normalisation, onset-based chat-lag estimation, availability-renormalised weighted fusion, agreement bonus, static-screen penalty; short candidates (build-up/reaction walk, length limits, snapping to cuts/pauses/sentences, de-duplication) and long 5–10 min segments split at menus and chapter changes; `why` records; weight presets (default, fps, moba, horror, chatting); self-contained `timeline.html`.
- `buckclips run <source> [--until STAGE]` runs the pipeline (currently through `detect.candidates`) and prints a candidate table.
- `buckclips.testing.synth`: synthetic gameplay stream and chat with known highlights for tests.
