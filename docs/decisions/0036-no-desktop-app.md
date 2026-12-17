# 0036. Ship no desktop app; the open-source edition runs in the browser

- Status: accepted (owner decision, 2026-12-17)
- Date: 2026-12-17
- Related: 0028, 0029; supersedes the desktop app part of 0031

## Context

ADR 0031 added a native desktop app for macOS (`.dmg`) and Windows (installer) to the open-source edition: an Electron shell, a bundled Python engine, an LGPL FFmpeg built from source, signing, notarization and auto-updates. A first build was merged with its own CI workflow.

The owner has decided not to ship it. Keeping it would mean paying for Apple and Windows signing certificates, running a release pipeline for two platforms and supporting installers, all for an edition that earns nothing.

## Decision

- No desktop app in the open-source edition. Removed: `desktop/`, `scripts/desktop/`, `.github/workflows/desktop.yml` and `docs/desktop.md`.
- The open-source edition is the CLI, the local web app (`buckclips serve`, in the browser), Docker, the REST API and the MCP server. It still runs on macOS, Windows and Linux.
- The MCP part of 0031 stays.
- General features the app used stay, because the CLI and web app use them too:
  - API keys and alert secrets kept in the OS keychain;
  - `buckclips serve --port 0 --announce`;
  - the optional `BUCKCLIPS_LAUNCH_TOKEN`;
  - `python -m buckclips_cli`;
  - encoder fallbacks for FFmpeg builds without x264.

## Alternatives considered

- **Keep the app, free (0031):** the costs above, with no revenue to pay for them.
- **Make the app the paid product (the original plan's D1):** ADR 0029 already put the paid line at the hosted buckclips Cloud.

## Consequences

- People who won't use a terminal need Docker or buckclips Cloud. The README and the self-hosting guide carry that.
- No signing certificates or desktop release pipeline to maintain.
- Bringing the app back means restoring it from git history (PR #5, `feat/desktop`) and writing a new ADR.
