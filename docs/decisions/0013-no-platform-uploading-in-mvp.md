# 0013. Leave platform uploading out of v0.1

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q9

## Context

Uploading to YouTube, TikTok and Instagram needs OAuth app registration, platform review, quota handling and safety limits. That is a lot of code. It is not needed to produce clips.

## Decision

- v0.1 produces files plus metadata:
  - video;
  - thumbnail;
  - `metadata.json`;
  - a copy-paste friendly `post.txt`.
- Platform upload is Phase C. It will live in `buckclips.publish`, be opt-in, and ship with safety limits enabled by default: daily cap, minimum interval and manual approval.
- `package` (metadata and thumbnails) stays separate from `publish` (uploading).

## Alternatives considered

- **YouTube upload in MVP.** Delays the core value, and the OAuth setup hurts the 5-minute quickstart.

## Consequences

- None for core design. The `metadata.json` shape is designed to feed uploaders later.
