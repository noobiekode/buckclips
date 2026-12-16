# 0030. Autopilot: watch a channel, clip every new video

- Status: accepted
- Date: 2026-12-16
- Related: 0003, 0028, 0029

## Context

Creators want clips of every new upload or stream without pasting each link. The owner wants this in the open-source edition: people who bring their own AI keys can clip as much as they like, including automatically. The hosted product later runs the same thing around the clock on cloud workers, so nothing has to stay switched on.

## Decision

- A **watch** is a channel or playlist link plus clip options (the subset of a run request that makes sense per video: preset, clip length, caption style, AI ranking, spend cap, language, long cuts) and a check interval (10 min to 24 h, 30 min by default).
- A **check** lists the channel's newest entries with yt-dlp in flat mode (metadata only, 12 entries per feed). A bare YouTube channel is read from its `/videos` and `/streams` tabs, because streamers' VODs live under `/streams`. A bare Twitch channel is read from its past broadcasts. Any other link (a playlist, one tab, another site) is used as given.
- The **first check only remembers** what is already there, so adding a channel never clips its back catalogue. The user may ask for the newest video to be clipped straight away (`backfill`).
- Later checks queue an ordinary `run` job for each unseen, finished video, newest first, **at most three a check**. The rest are remembered without clipping, so a burst of uploads can't flood the queue. Live and upcoming entries are skipped and not remembered, so they are picked up once they have finished.
- Runs go through the same validation as `POST /runs` (`queue_run`). A video that fails to queue is not remembered, so it is retried on the next check. A listing error is kept on the watch with its fix hint and shown in the UI.
- Watches are stored in `<workspace>/.buckclips/autopilot.json` (one small file, written atomically). The local server checks due watches from a daemon thread every 30 s, only while it runs.
- `AppOptions.allow_autopilot` turns it off. The hosted app turns it off until the cloud version (scheduled checks on workers, per-plan limits) is built.

## Consequences

- No new dependencies. A check is a few metadata requests per channel, so 30 minutes is a polite default for YouTube.
- Clipping only happens while `buckclips serve` is running on the user's computer. That limit is the honest difference from the paid cloud Autopilot.
- If YouTube's bot check blocks listings, the watch shows the same fix as a failed run.
