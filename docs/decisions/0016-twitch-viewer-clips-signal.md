# 0016. Use Twitch viewer clips as an optional signal (official API)

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q6

## Context

Clips made by viewers of a Twitch VOD are a strong crowd-sourced highlight signal. The Twitch Helix `Get Clips` endpoint is **documented and official**. It needs a free app client ID and secret (client-credentials flow, no user login).

## Decision

- `signals.viewer_clips` is enabled automatically when the source is a Twitch VOD and both `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` are set.
- Otherwise the signal is unavailable, and its weight is redistributed.
- Because the API is official, this is **not** experimental, unlike the chat fetchers (ADR 0008).
- Clips are matched to the VOD by `video_id` and positioned by `vod_offset`.

## Consequences

- `.env.example` documents both variables, with a link to create a Twitch app.
