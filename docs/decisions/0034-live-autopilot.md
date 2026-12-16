# 0034. Autopilot starts a live session when a watched channel goes live

- Status: accepted
- Date: 2026-12-17
- Related: 0027 (live clipping), 0030 (Autopilot)

## Context

Autopilot (ADR 0030) clips a channel's new videos once they are finished. For streamers the stronger promise is clips *during* the stream, which live clipping (ADR 0027) already does, but only after someone presses Start. No open-source clipper starts recording on its own.

## Decision

- A watch has a `live` switch (off by default). It works for YouTube and Twitch channel links: YouTube answers at `<channel>/live`, a Twitch channel's own page is its stream. Playlists and other sites can't turn it on (422).
- Every 3 minutes (`LIVE_EVERY_MIN`), separate from the video check, a watch with `live` on asks yt-dlp for that page's metadata, one request without downloading. "Not currently live", "offline" and similar answers mean not live; other errors are kept on the watch as `live_error` and shown.
- A stream that is live and not yet in the watch's `live_seen` starts an ordinary `live` job with the stream's own page as its URL. One session per stream: its id goes into `live_seen`, and into `seen` too, so its YouTube replay (same id) isn't clipped again as a new video.
- The server records one live session at a time. If another is running, the start fails, the reason is shown, and the stream is tried again on the next check, so it starts as soon as the other session ends.
- History entries say which kind they are (`video` or `live`).

## Consequences

- A session starts within about 3 minutes of going live, while `buckclips serve` runs. The live session itself decides when the stream is over (ADR 0027).
- On Twitch the replay has a different id from the live stream, so a finished stream can also be clipped later as a video. That gives a second pass over the whole broadcast; turning it off is a possible later option.
- The hosted product keeps live sessions off (`allow_live`), and the switch is then not offered.
