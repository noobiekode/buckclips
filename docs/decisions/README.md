# Architecture Decision Records

Each significant design decision gets a short record covering its context, the decision, the alternatives considered and the consequences. To add one, copy [`0000-template.md`](0000-template.md), take the next number, and link it here. If a decision changes, write a new ADR and mark the old one *superseded*; never rewrite history.

| # | Decision |
|---|---|
| [0001](0001-monorepo-uv-workspace.md) | Use a monorepo with a uv workspace |
| [0002](0002-litellm-and-model-roles.md) | Call LLMs through LiteLLM, selected by role in config |
| [0003](0003-artifact-pipeline-and-workspace.md) | Run the pipeline as stages over JSON artifacts in a project workspace |
| [0004](0004-edit-plan-format.md) | Represent every clip as a declarative edit plan |
| [0005](0005-ffmpeg-only-rendering.md) | Render with one FFmpeg filtergraph per clip, using auto-detected encoders |
| [0006](0006-original-code-and-licensing-policy.md) | Write all code originally; keep dependencies permissive |
| [0007](0007-staged-download-and-quality-defaults.md) | Use staged downloads for long sources and render at up to 1080p60 |
| [0008](0008-chat-sources.md) | Make chat optional: import by default, experimental fetchers as plugins |
| [0009](0009-llm-cost-control.md) | Estimate LLM cost up front, enforce a per-run cap and log actual spend |
| [0010](0010-job-queue-and-plugin-entry-points.md) | Use a SQLite job queue locally, and entry-point plugins for anything the hosted version swaps |
| [0011](0011-platform-support.md) | Support macOS Apple Silicon first, Linux second and Windows on a best-effort basis |
| [0012](0012-languages.md) | Transcribe and caption in the source language; make cue lexicons per language |
| [0013](0013-no-platform-uploading-in-mvp.md) | Leave platform uploading out of v0.1 |
| [0014](0014-web-ui-delivery-and-versioned-api.md) | Serve the web UI as a static Next.js export behind a versioned HTTP API |
| [0015](0015-test-media.md) | Generate synthetic test media; never commit third-party footage |
| [0016](0016-twitch-viewer-clips-signal.md) | Use Twitch viewer clips as an optional signal (official API) |
| [0017](0017-configuration-system.md) | Configure through one typed Settings model, layered from TOML, environment and flags |
| [0018](0018-face-detection-licensing.md) | Detect faces with OpenCV YuNet, not YOLO/ultralytics |
| [0019](0019-ffmpeg-build-requirements.md) | Require FFmpeg with libass, and detect and explain missing features |
| [0020](0020-secret-redaction-at-sinks.md) | Keep API keys out of every output by redacting at the sinks |
| [0021](0021-language-detection-and-non-latin-scripts.md) | Detect the language from sampled probabilities, and make repetition checks script-aware |
| [0022](0022-caption-script-and-transliteration.md) | Caption Hindi streams in romanized Hinglish by default, transliterated by the cheap model |
| [0023](0023-render-v1.md) | Render v1: plan stage, motion crop with sendcmd ramps, audio-aligned staged ranges, two-pass loudness |
| [0024](0024-captions.md) | Burn word-by-word ASS captions with bundled Poppins fonts |
| [0025](0025-facecam-layouts.md) | Facecam detection and stacked/inset 9:16 layouts (amends 0018: model bundled) |
| [0026](0026-packaging.md) | Package clips with model-written text and layout-matched thumbnails |
| [0027](0027-live-clipping.md) | Live-stream clipping: recorder, two-speed detection, live chat |
| [0028](0028-local-server.md) | Local server: jobs in child processes, localhost-only API, UI built on demand |
| [0029](0029-open-core-boundary.md) | Open core: what is open source and what the hosted product adds |
| [0030](0030-autopilot.md) | Autopilot: watch a channel, clip every new video |
| [0031](0031-open-source-desktop-app-and-mcp.md) | The MCP server grows (its desktop app part is superseded by 0036) |
| [0032](0032-caption-style-gallery.md) | Caption style gallery: more looks, a per-word box layer, real previews |
| [0033](0033-caption-safe-zones.md) | Caption safe zones: keep text clear of TikTok, Shorts and Reels buttons |
| [0034](0034-live-autopilot.md) | Autopilot starts a live session when a watched channel goes live |
| [0035](0035-alerts.md) | Alerts: Discord, Telegram and a signed webhook when clips are ready |
| [0036](0036-no-desktop-app.md) | No desktop app: the open-source edition runs in the browser |
| [0037](0037-speaker-tracking.md) | Speaker tracking: a 9:16 crop that follows whoever is talking |
| [0038](0038-find-a-moment.md) | Find a moment: clips of what the user describes |
| [0039](0039-clip-part-of-a-video.md) | Clip part of a video: only that part is downloaded and analysed |
| [0040](0040-split-layout.md) | Split layout: two people in two stacked bands |
