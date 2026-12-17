# buckclips roadmap

What the open-source edition has, what comes next, and what it won't do.

**Rule:** the free edition is everything one person needs to make great clips on their own computer, with no limits and no watermark, on their own AI key, a free local model, or no key at all. buckclips Cloud sells convenience: no setup or keys, fast cloud GPUs, 24/7 Autopilot, the timeline editor, publishing, teams and the hosted API ([ADR 0029](decisions/0029-open-core-boundary.md)).

Already built: VOD and live clipping, multi-signal detection with reasons, AI ranking with a vision check, captions (11 styles with a preview gallery), facecam layouts, titles and thumbnails, the simple clip editor, the local web app, the CLI, a local MCP server, keys in the keychain, Autopilot ([ADR 0030](decisions/0030-autopilot.md)), and a neo-brutalist web app with dark mode.

## Done since this list was made

| What | When | Notes |
|---|---|---|
| **Caption style gallery** | 2026-12-16 | 11 styles with real preview images in the Create page and the clip editor ([ADR 0032](decisions/0032-caption-style-gallery.md)). Emoji captions and text behind the speaker stay ideas: they need image overlays and person segmentation. |
| **New web design** (not on the list) | 2026-12-17 | Neo-brutalist look in light and dark. Create is one paste box with stream types as tabs and a meter of what the chosen type listens for, drawn from its real detection weights. |
| **CI green on main** | 2026-12-17 | Lint, web build and tests on Ubuntu and macOS, Python 3.11 and 3.12. |
| **Autopilot for live streams** | 2026-12-17 | A watched YouTube or Twitch channel going live starts a live clipping session by itself ([ADR 0034](decisions/0034-live-autopilot.md)). |
| **Alerts and webhooks** | 2026-12-17 | Discord, Telegram or a signed JSON webhook when clips are ready, a run fails or a live session ends ([ADR 0035](decisions/0035-alerts.md)). |
| **MCP and agents** (#7) | 2026-12-17 | `buckclips serve --mcp` serves MCP over HTTP at `/mcp`; new tools `check_setup`, `export_clip`, `delete_project`; **Settings → AI agents** with a snippet, copy and **Test** button per client. |
| **Safe zones** (#2) | 2026-12-17 | Captions and the hook stay clear of TikTok, Shorts and Reels buttons and text; `captions.safe_zone`, `all` by default ([ADR 0033](decisions/0033-caption-safe-zones.md)). |

## Next, in this order

| # | What | Why it helps people share it | Size |
|---|---|---|---|
| 1 | **Free local AI**: Ollama, LM Studio or any OpenAI-compatible URL in Settings (`api_base` per role), a Test button, cost per hour shown | "Free forever, no keys, nothing leaves your computer" is the line that spreads | S |
| 5 | **Public v0.2 launch**: a real before-and-after demo GIF, a tagged release, a Hindi README, an "ask your coding agent to install it" prompt, listings on AlternativeTo, awesome-lists and MCP directories | Turns the features into stars and visitors for the Cloud funnel | S |
| 8 | **Free tools**: caption any video, reframe to 9:16, cut silences, export SRT, YouTube chapters for a VOD | Each tool is a "free X tool" page that brings people in | M |
| 9 | **Windows as a first-class platform**: Windows CI, encoders, FFmpeg discovery (Phase 4) | Most streamers are on Windows | M |

## Stays in buckclips Cloud (paid)

The multi-track timeline editor and AI edits by prompt; publishing and scheduling; Autopilot that runs 24/7 in the cloud; brand kits shared with a team; team workspaces; the hosted API and MCP with keys; 4K and Premiere/DaVinci XML export; caption translation and dubbing; managed AI keys and cloud GPUs.

## Not building

Script-to-video, motion graphics, AI voiceover and trend scouting; they pull us away from clipping streams, and TikTok scouting with session cookies (against TikTok's terms).
