# `buckclips.ingest`

**Job:** turn a URL or local file into project artifacts:

- **metadata:** `source.json`;
- **analysis media:** `media.json`, `media/audio.wav`, `media/proxy.*`;
- **chat:** `chat.json`.

After detection, `ingest.ranges` (`buckclips.ingest.ranges.RANGES`) says which file each edit plan renders from, and in staged mode downloads just those ranges and aligns them by audio ([ADR 0023](../../../docs/decisions/0023-render-v1.md)).

## Public interface

| Name | What it does |
|---|---|
| `INGEST_STAGES` = `(PROBE, ANALYSIS, CHAT)` | The three pipeline stages ([pipeline.md](../../../docs/pipeline.md)). |
| `IngestError` | User-facing failure with an optional `hint`, e.g. "use cookies". |
| `clip_range` | Clipping only part of a video (`ingest.from_s`/`to_s`, ADR 0039): `parse_time`, `resolve`, `apply` (the part as the project sees it), `shift_chat`, `offset`. |
| `import_chat_file(workspace_root, path)` | Copies a chat file into `inputs/chat_import`, so it is part of the cache key. |
| `is_local_source(s)` | True for an existing local file path. |
| `ranges.RANGES` | The `ingest.ranges` stage (runs after `plan`). |
| `ranges.find_offset(reference, snippet, start)` | Energy-normalised FFT cross-correlation; returns the source time and confidence. |
| `ytdlp.download(...)` | Downloads in a **child process** that can always be killed. Supports format, output template, `ranges` and a progress callback. |
| `ytdlp.extract_metadata(url, settings)` | Fetches metadata only. Rejects playlists and channels, live or upcoming streams and still-processing VODs, with clear messages. |
| `chat.parse_chat_file(path)` | Auto-detects buckclips JSONL, TwitchDownloader JSON or yt-dlp `live_chat.json`. |
| `chat.ChatSource` / `load_plugins(settings)` | Protocol and loader for chat fetchers (entry-point group `buckclips.chat_sources`). |

## Download modes ([ADR 0007](../../../docs/decisions/0007-staged-download-and-quality-defaults.md))

| Mode | When | What `ingest.analysis` fetches |
|---|---|---|
| `local` | Input is a file | Nothing: audio and proxy are derived from the file, and `render_source` points at the original |
| `full` | URL, duration ≤ `staged_threshold_min` (or forced) | One video at ≤ `max_height`, then audio and proxy derived locally |
| `staged` | URL, longer than the threshold | Audio only, plus the platform's own ≤ `proxy_height` rendition. Full quality is fetched later, only for chosen ranges. |

## Design notes

- **Child process for downloads.** yt-dlp's ranged and live downloads run through its FFmpeg downloader, which neither reports progress nor honours cancellation hooks. Killing a process always works.
- **H.264 preferred** (`format_sort vcodec:h264`): cheap to decode everywhere. AV1 and HEVC have broken decoders in other clippers.
- **Main audio track** is chosen explicitly, never a commentary or dub track.
- **Chat is optional** ([ADR 0008](../../../docs/decisions/0008-chat-sources.md)):
  - `chat.json` is always written, with `available: false` when there's no chat.
  - Plugin failures become warnings, never errors.
  - Author names are pseudonymised (hashed); we only need to count distinct chatters.
