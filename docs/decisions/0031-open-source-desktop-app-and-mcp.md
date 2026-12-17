# 0031. The desktop app is part of the open-source edition; the MCP server grows

- Status: desktop part superseded by [0036](0036-no-desktop-app.md) (2026-12-17); the MCP part stays accepted (owner decision, 2026-12-16)
- Date: 2026-12-16
- Related: 0028, 0029; changes decision D1 in the original plan

## Context

The original plan (D1) made the desktop app the paid product. ADR 0029 then moved the paid line to the hosted product (buckclips Cloud). The owner has now decided that the open-source edition gets a native desktop app too, and that the MCP server should grow.

## Decision

### Desktop app (open source, free)

- A native app for **macOS (Apple Silicon, M1 or later) as a `.dmg`** and **Windows 10/11 64-bit as an `.msi`**, built from this repository under MIT.
- Stack and packaging as in the original plan's Phase 5: Electron showing the same web UI, starting `buckclips serve` as a child process on a random local port with a one-time token, a bundled standalone Python and locked environment, an LGPL FFmpeg with libass, yt-dlp, models downloaded on first run, keys in the OS keychain.
- Signed and notarized on macOS; signed on Windows so SmartScreen doesn't block it. Updates from GitHub Releases with signed checksums.
- A download page that recommends the build for the visitor's computer and shows the version (calendar versions, e.g. `v2026.12.12`).
- No licence keys or payment code in the app. Phase 6 "selling it" applies to buckclips Cloud, not to the app.

### MCP server

- Keep the local stdio server (`buckclips mcp`), which already makes, lists, edits and cancels clips.
- Add a Streamable HTTP transport (`/mcp`) for self-hosters, behind the same Host/Origin checks, off by default.
- Add tools for uploading a local file (as `PUT /uploads` does), health and settings, presets, downloading a clip's files to a path the user chooses, and deleting a project.
- A hosted MCP for buckclips Cloud (API keys or OAuth sign-in, custom connectors in Claude, ChatGPT and other clients) belongs to the hosted product (ADR 0029).
- Its own README with setup for Claude Code, Claude Desktop, Cursor and other clients, and example prompts.

## Alternatives considered

- **Paid desktop app (old D1).** Revenue from the app, but the open edition would need Terminal, Homebrew and Python, which keeps most streamers away. The hosted product is the paid offer instead.
- **Tauri instead of Electron.** Lighter shell, but Python and the models dominate the size anyway (D2).

## Consequences

- The open edition reaches people who would never use a terminal, which is what gets it into the top open-source clippers.
- Signing certificates and a release pipeline become project costs without app revenue to pay for them.
- Server seams used by the app (random port, one-time token) become public contracts like the ones in ADR 0029.

## Amendment (2026-12-17, first build)

- **Windows installer is NSIS (`.exe`), not `.msi`:** electron-updater updates NSIS installs in place; it can't update an MSI install. A per-user NSIS install also needs no administrator rights.
- **macOS 12+, Apple Silicon only** for now; an Intel build needs an x64 runner and its own FFmpeg build.
- **Projects folder:** `Movies/buckclips` (macOS), `Videos\buckclips` (Windows), via `BUCKCLIPS_PATHS__WORKSPACE_ROOT`.
- **Engine start:** `python -m buckclips_cli serve --port 0 --announce --no-open` with `BUCKCLIPS_LAUNCH_TOKEN` in the environment; the server binds the socket itself so port 0 works, and prints `{"event": "listening", "port": N}`. The token is traded for an HttpOnly, SameSite=Strict cookie at `/_launch`, so `fetch`, event streams and `<video>` all carry it.
- **What's bundled:** python-build-standalone 3.12, packages from `uv.lock` with hashes, FFmpeg (macOS: built from source, LGPL, libass + VideoToolbox; Windows: BtbN's LGPL build), Deno for yt-dlp. All pinned in `desktop/runtime-lock.json`. Details in `docs/desktop.md`.
- **Signing and updates** switch on when the certificate secrets exist; until then CI makes unsigned (macOS: ad hoc) builds.
