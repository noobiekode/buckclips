# 0008. Make chat optional: import by default, experimental fetchers as plugins

- Status: accepted
- Date: 2026-11-19
- Answers: Open Question Q5

## Context

Chat velocity and emotes are a strong highlight signal, but chat replay is unevenly available:

- **YouTube:** yt-dlp downloads it (`live_chat`).
- **Twitch:** yt-dlp removed VOD chat (`rechat`) in 2026.06.09. The only source is Twitch's undocumented GraphQL API.
- **Kick:** no support in yt-dlp. Only undocumented endpoints exist.

## Decision

- Chat is **optional everywhere**. The pipeline, the scorer and the docs must work fully without it, and signal weights are renormalised over the signals that are available.
- Chat sources are a separate adapter family (`buckclips.ingest.chat`), independent of video sources. All of them normalise to `ChatLog` / `ChatMessage`.
- Supported by default:
  - **chat file import** (`--chat path`), in these formats:
    - our own JSONL;
    - TwitchDownloader JSON;
    - yt-dlp `live_chat.json`;
  - **YouTube chat via yt-dlp**, which uses a documented yt-dlp feature.
- **Twitch GraphQL and Kick fetchers** are **experimental plugins**:
  - disabled unless `chat.experimental_fetchers = true`;
  - registered through the `buckclips.chat_sources` entry point;
  - every call is wrapped so any exception becomes a logged warning and "no chat", never a failed run;
  - the CLI prints a clear "experimental, may break or violate platform terms" notice when they are enabled.

## Alternatives considered

- **Twitch/Kick fetchers on by default.** Fragile and possibly against the platforms' terms; a breakage would look like a buckclips bug.
- **No Twitch/Kick chat at all.** Loses the best signal for the main audience.

## Consequences

- The plugin entry-point mechanism (ADR 0010) is needed in v0.1.
