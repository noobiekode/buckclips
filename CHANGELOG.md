# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Free tools** (docs/tools.md): `buckclips caption <video>` captions a whole video (9:16 reframed or 16:9) without picking moments, through the normal stages, with title and thumbnail; `buckclips subtitles <project>` exports SRT or WebVTT for the whole video or one clip (`--clip`, in the clip's time, with its edits and romanization).
- **Desktop app for macOS and Windows** (`desktop/`, ADR 0031, docs/desktop.md). The local app in its own window with Python, an LGPL FFmpeg with captions, yt-dlp and Deno bundled: no Terminal, Homebrew or Python. It starts the engine with a one-time token on a free port, keeps projects in Movies/Videos → buckclips, and updates from GitHub Releases. `scripts/desktop/stage_runtime.py` stages the hash-pinned engine; CI builds a `.dmg` (Apple Silicon) and a Windows installer, starts each one and checks the UI appears. Signing switches on when the certificates are added.
- `buckclips serve`: `--port 0` picks a free port, `--announce` prints it as JSON, and `BUCKCLIPS_LAUNCH_TOKEN` makes every request need that token (for the desktop app).
- **AI agents (MCP):** `buckclips serve --mcp` also serves MCP over Streamable HTTP at `/mcp` (off by default, same Host/Origin checks, shares the app's projects and job queue). New tools: `check_setup`, `export_clip` (copy a clip's files to a folder) and `delete_project` (needs `confirm: true`). **Settings → AI agents (MCP)** shows the Claude Code command and the Claude Desktop / Cursor config for this computer with copy buttons (`GET /agents`), so it works from the desktop app too. `python -m buckclips_cli` runs the CLI.
- **More AI providers in Settings → API keys:** Groq (fast hosted transcription), xAI (Grok), DeepSeek and Mistral, next to Anthropic, Gemini, OpenAI and OpenRouter.
- **Alerts.** A Discord message, a Telegram message or a signed JSON webhook (for n8n, Zapier or a script) when a video's clips are ready, a run fails or a live session ends. Set up in Settings → Alerts with a test button; saved in the system keychain (ADR 0035, docs/alerts.md).
- **Safe zones in the app.** Pick which apps captions keep clear of in **Settings → Captions on shorts** (the default) or per run in **Create → Captions**, each with a tiny phone showing what the app covers. The clip editor can shade what TikTok, Shorts or Reels cover on top of the clip, with mock buttons and description. `buckclips run --safe-zone`, `POST /runs`, Autopilot and the MCP tool `make_clips` take it too.
- **Free local AI.** Pick and title clips with a model on your own computer: Ollama, LM Studio or any OpenAI-compatible server, with no key and no cost. **Settings → Free local AI** finds your models (and which can see pictures), tests one, and switches every role to it. Local models count as free in estimates and the spend cap, get a 16k context window on Ollama and must answer in the exact shape buckclips asks for (every field filled), and `buckclips doctor` checks the server. Settings shows the worst-case AI cost of an hour of video for the chosen models.
- **Autopilot records live streams.** Turn on "Record live streams too" for a YouTube or Twitch channel and buckclips starts a live clipping session by itself when the channel goes live, checking every 3 minutes while `buckclips serve` runs. One session per stream; if another session is recording, it starts as soon as that one ends (ADR 0034).
- **Safe zones for shorts.** Captions and the hook line now stay clear of the buttons, channel name and description that TikTok, YouTube Shorts and Instagram Reels draw over a short. `captions.safe_zone` picks the platform (`all` by default, or `tiktok`, `shorts`, `reels`, `none`). With `all`, captions on shorts sit higher than before (about 58 % of the height instead of 70 %) and slightly left of centre, away from the right-hand buttons. Existing clips change only when re-rendered (ADR 0033).
- **New look for the web app.** A soft neo-brutalist design: cream page, black outlines, hard shadows that press in, a yellow accent and serif headings, with a dark mode toggle in the sidebar that remembers your choice. The Create page is now one paste box: stream types are folder tabs on top of it, and a meter underneath shows how much each signal (loudness, chat, motion, words and more) counts for the chosen type, from its real detection weights (`preset_weights` in `/settings`).
- **Caption style gallery.** Seven new caption looks: Punch (green box behind the word being said), Loud, Neon, Highlighter, Social, Podcast and Minimal, next to Bold, Pop, Boxed and Clean. The Create wizard and the clip editor show a gallery of real previews rendered by the caption engine (`scripts/caption_previews.py`). The MCP server can set a clip's style and list them (`list_caption_styles`) (ADR 0032).
- **Docs.** README "Ways to use" table, a fuller Features list and a docs index; ADR 0031 (open-source desktop app, MCP plans); new guides: setup, self-hosting tutorial (Docker Compose), app guide, API reference (REST, events, MCP) and development.
- **Autopilot.** Add a YouTube channel, Twitch channel or playlist on the new Autopilot page, and buckclips clips every new video it posts with the settings you chose. It checks every 15 minutes to 12 hours, skips live streams until they've finished, never clips a channel's back catalogue (unless you ask for the newest video now), and shows a fix when a check fails. Runs while `buckclips serve` is running; no limits, with your own AI key or none (ADR 0030).
- Clearer error when macOS blocks reading browser cookies, with how to fix it.
- **API keys in Settings.** Paste an Anthropic, Google Gemini, OpenAI or OpenRouter key in the web app; it is saved in the system keychain (Keychain on macOS), never in a file, and used at once. Environment variables and `.env` still win. Not offered on hosted servers.
- **Pick the AI provider in Settings.** One click switches every model role to Claude or Gemini (`gemini-flash-latest` / `gemini-pro-latest`), or set each role's model; saved to the user config file.
- **New web app look and layout.** A flat "glass" design (Geist type, one dark backdrop, a blue accent), a grouped sidebar (Create, Library, Jobs, Live, Settings) with live job progress and a "Ready to clip" status, a step-by-step Create wizard (Video → Clips → Captions → Review, ⌘↵ to generate), a searchable Library, a Jobs page (active jobs and history) and a sectioned Settings page.
- Runs can turn captions off (`caption_style: "none"`).
- Project scaffold: uv workspace (`core/`, `cli/`), CI, community files, documentation skeleton.
- Architecture decision records 0001–0019 (`docs/decisions/`).
- Phase 1 design analysis (`docs/ANALYSIS.md`).
- `buckclips.config`: layered, typed settings (defaults.toml → user → project → env → overrides); `buckclips config show`.
- `buckclips.models`: artifact base class with schema versions, `TimeRange`, manifest and media-info models.
- `buckclips.pipeline`: workspace, stage contract, cached runner with progress events and atomic artifact I/O.
- `buckclips.media`: ffmpeg discovery preferring libass builds, ffprobe wrapper (rotation, VFR, secondary audio tracks), encoder probing (VideoToolbox → NVENC/QSV → x264), two-level filter escaping.
- `buckclips doctor`: checks Python, ffmpeg/filters/libass, encoder, yt-dlp, JS runtime, transcription backend and API keys, with fixes.
- Generated configuration reference (`docs/configuration.md`).
- `buckclips.ingest`: `ingest.probe`, `ingest.analysis`, `ingest.chat` stages; yt-dlp downloads in a killable child process; full / staged / local download modes; 16 kHz audio and low-res proxy derivation; friendly errors for playlists, live/processing VODs, bot checks.
- Chat import from buckclips JSONL, TwitchDownloader JSON and yt-dlp YouTube `live_chat.json`; YouTube chat fetched automatically; `buckclips.chat_sources` plugin entry point with failure isolation.
- `buckclips ingest <url-or-file> [--chat FILE]` command with live progress.
- `buckclips.transcribe`: mlx-whisper, faster-whisper and hosted-API (LiteLLM) backends plus a `buckclips.transcribers` plugin entry point; silence-aligned chunking with per-chunk checkpoints (resume after interruption); language pinning; hallucination filtering and word-timing repair.
- `buckclips.signals`: `signals` stage computing `audio.loudness`, `audio.onset`, `audio.voice` (speech-gated), `video.motion`, `video.cuts`, `video.static` (penalty), `transcript.cues` (TOML lexicons per language), `chat.velocity` (exact distinct chatters), `chat.hype` (per-category reaction events) and `external.heatmap`; `buckclips.signals` plugin entry point with failure isolation.
- `buckclips.detect`: `detect.candidates` stage with rolling robust z-score normalisation, onset-based chat-lag estimation, availability-renormalised weighted fusion, agreement bonus, static-screen penalty; short candidates (build-up/reaction walk, length limits, snapping to cuts/pauses/sentences, de-duplication) and long 5–10 min segments split at menus and chapter changes; `why` records; weight presets (default, fps, moba, horror, chatting); self-contained `timeline.html`.
- `buckclips.providers`: role-based LiteLLM calls with JSON-schema validation, repair loop, refusal and truncation handling; `CostMeter` with config/LiteLLM pricing, per-call worst-case reservation against the per-run cap, `llm_calls.jsonl` (no content) and summaries.
- `detect.rank` stage: batch scoring (bulk model), comparative rerank with line-id-only boundary moves and hooks (rank model), 8-frame contact-sheet vision review rejecting menus/lobbies/BRB (vision model), configurable final-score weights; graceful fallback to signal ranking without a key, on budget exhaustion, or on provider errors.
- `buckclips run` shows an LLM cost estimate and asks above `cost.confirm_above_usd` (`--yes` to skip), shares one cost cap across the run, writes `run_summary.json` and prints spend.

- API key redaction (ADR 0020): secret env values and key-shaped strings are removed from every artifact, `llm_calls.jsonl`, stage errors and warnings, log records (including LiteLLM's) and CLI errors.
- `buckclips run --max-cost USD` overrides the per-run LLM cap; `--max-height PX` sets the download and render resolution cap (default 1080).
- `docs/release-checklist.md`, including replacing the Code of Conduct contact placeholder before v0.1.

- Language detection from 15 windows across the stream using Whisper's probabilities: any non-English language clearly present in enough windows beats English (game dialogue, intros), with configurable thresholds (`transcribe.language_min_prob`, `transcribe.language_min_windows`); `transcribe/language.json`; `buckclips run --language CODE` (ADR 0021).
- Silero voice activity detection before mlx-whisper (`transcribe.vad`, `buckclips.transcribe.vad`); `silero-vad` (MIT) is installed automatically on Apple Silicon, where its torch dependency is already present. Elsewhere it's used when installed.
- Hindi/Hinglish transcript-cue lexicon (`lexicons/hi.toml`, proposed) and romanized Hinglish chat tokens; the English lexicon also applies to non-English transcripts.

- Rendering (A7, ADR 0023): `plan` stage writes an edit plan per selected clip (`plans/<id>.json`); `ingest.ranges` maps plans to media and, for staged downloads, fetches only the padded clip ranges and aligns them to the source by audio cross-correlation; `render` produces `clips/<id>/video.mp4` with one FFmpeg filtergraph per clip.
- 9:16 shorts follow the action: a motion-crop track from the analysis proxy (dead zone, 1 s commit, speed cap), played back with `sendcmd` linear ramps. `render.short_crop = "center"` disables it. Long clips are letterboxed 16:9.
- Two-pass `loudnorm` to −14 LUFS / −1 dBTP; constant frame rate capped at `render.max_fps`; output short side `min(render.max_height, source height)`; `+faststart` MP4s.
- Only clips whose plan, media or render settings changed are re-rendered. `buckclips render <project | plan file> [--force]` re-renders after hand edits; `buckclips run` lists the rendered clips.
- New settings: `render.quality`, `render.short_crop`, `render.crop_dead_zone`, `render.crop_max_speed`, `render.target_lufs`, `render.true_peak_db`, `render.lra`.

- Captions (A8, ADR 0024): word-by-word ASS captions burned into every clip with a highlighted active word; styles `bold`, `pop`, `boxed`, `clean`; safe-area placement for shorts; bundled Poppins fonts (OFL) covering Latin and Devanagari; new `[captions]` settings; `docs/captions.md`.

- Romanized Hinglish captions (A8, ADR 0022): `captions.script` (`auto`/`roman`/`native`); the `package` model romanizes each clip's words one for one (English loanwords back to English), with a dependency-free Devanagari fallback (schwa deletion, everyday Hinglish spellings) when there's no key or budget. Stored per plan as `captions.display`, editable.

- Facecam layouts (A9, ADR 0025): `layout` stage finds the webcam overlay once per stream (YuNet faces, still-image rejection, room-region outline) and writes `facecam.json` + `facecam_debug.jpg`; shorts use `stacked` (cam on top, captions on the seam) or `inset`, checked per clip and falling back to the crop when the cam isn't visible; the cam is cropped around the face; gameplay tracking ignores the cam and stays off it; `--facecam x,y,w,h|none|auto` on `run` and `render`; `render.short_layout`, `render.cam_share`; `docs/layouts.md`.

- Packaging (A10, ADR 0026): `package` stage writes a title, description and hashtags per clip with the `package` model (batched; romanized Hinglish for Hindi streams; plan metadata wins; no-key fallback) and a thumbnail from the sharpest frame near the peak, rendered in the clip's own layout with the title drawn on; `clips/<id>/metadata.json` with ready-to-paste `post_text`; per-clip keys so unchanged clips are never re-sent; `[package]` settings.

- `gallery.html` per project (written by `package`): every clip playable in the browser with its title, description, hashtags, "why this clip" and copy buttons; `buckclips gallery <project> [--serve] [--open]` rebuilds it and can serve it on 127.0.0.1 with HTTP range support so videos seek in any browser.

- `buckclips doctor` checks the bundled caption font (a one-frame libass render that must pick Poppins) and the bundled face detector.

- README quickstart is final (fresh-clone verified), with first-run expectations; troubleshooting covers the first-run model download, facecam fixes, Hinglish captions without a key, gallery playback and machine heat.

- Live recording (live clipping L1, ADR 0027): `buckclips live <url>` records a YouTube/Twitch stream while it's live (yt-dlp resolves the stream; FFmpeg stream-copies 10 s segments, almost no CPU), `buckclips live --obs` records what OBS sends to 127.0.0.1. One stream timeline across reconnects (gaps measured and recorded), audio kept sample-aligned in `live/audio.pcm`, disk cap that never deletes the newest segment, `--minutes` limit; `[live]` settings; `docs/live.md`. `buckclips run` on a live URL now points to `buckclips live`.

- Live chat (live clipping L2): `buckclips live` follows Twitch chat (official IRC, anonymous, read-only) and YouTube live chat (yt-dlp, isolated and optional) while recording; messages are stored with the wall-clock time they were sent and placed on the stream timeline through the session's `wall_start`; authors hashed; `--chat URL` (for OBS mode) and `--no-chat`.

- Clipping while live (live clipping L3): `buckclips live` makes **drafts** seconds after a chat or loudness spike (measured against the stream's own last 5 minutes; chat needs ≥ 8 messages in 10 s) and **clips** every 5 minutes from the full pipeline with AI ranking (1 minute overlap, 2 clips per window, `$0.50` per stream-hour cap). Each draft/window is a normal sub-project cut from the recording without re-encoding, so captions, facecam, titles and thumbnails come from the existing stages. Windows confirm or drop the drafts they cover and drop duplicates; the session's facecam is reused once found; the last stretch is reviewed when the stream stops; `live/clips.json`; `--no-clips`.

- "Clip that!" (live clipping L4): press Enter in `buckclips live`, or run `buckclips clip <session> [--last N]` from another terminal (handed to the running session through a request file, or made directly after the stream), to save the last `live.manual_clip_s` seconds as a clip at once; manual clips are never dropped by AI windows.

- Best of the stream (live clipping L5): `buckclips best-of <session>` ranks the whole finished stream together and renders its best clips at full quality, reusing the windows' stitched transcripts (no second transcription). Live session gallery: `buckclips gallery <session>` shows your clips, AI picks and drafts (with status) and links the best-of.

- **Local web app (Phase 3, B1/B2; ADR 0028, 0029):** `buckclips serve` starts a web app on 127.0.0.1:
  - Paste a link, a file path, or drop/upload a video. Choose clip length, game preset, caption style, language, long cuts and AI ranking.
  - Every project shows its stages live (server-sent events) and can be cancelled. Cancelling kills FFmpeg and yt-dlp too, and the project is left resumable.
  - Clip grid sorted by a 0–100 score, with hover previews, "why this clip", copy post/title/all text, and video and thumbnail downloads.
  - Clip editor: trim by clicking transcript words, nudge ±1 s or set start/end at the playhead, edit title/description/hashtags, and pick a caption style and layout (facecam on top, inset, follow the action, fit). Save re-renders just that clip.
  - Live page: start a session from a live link or OBS. The session screen shows recording stats, a "Clip that!" button (hotkey C), stop, drafts / AI picks / your clips, and the best-of.
  - Settings show which AI roles have a key and the environment checks.
- **`buckclips_server`** (`server/`): FastAPI `/api/v1` for projects, files with HTTP ranges, plans (view/edit), transcript windows, uploads, runs, live sessions, "clip that!", stop, best-of, re-render and jobs with SSE. Jobs run in child processes on two lanes (live, work) from a job store (SQLite here). The local server refuses foreign `Host` headers and cross-origin state changes. Seams for a hosted edition: owner resolver, per-owner folders, pluggable job store, extra routers, run limits.
- `buckclips.actions`: the CLI's run / re-render / best-of / clip-that orchestration moved to core, so the CLI and the server share it (AGENTS.md rule 2). `buckclips render` now also refreshes titles and thumbnails.
- `buckclips mcp`: an MCP server (stdio) with `make_clips`, `list_projects`, `get_clips`, `edit_clip`, `job_status` and `cancel_job`, sharing the job queue with `buckclips serve`.
- `buckclips run --preset fps|moba|horror|chatting`, `--clip-length short|medium|long`, `--no-long`.
- `ingest.max_duration_min`: refuse sources longer than a limit before anything is downloaded.
- `buckclips doctor` warns when yt-dlp is more than 45 days old (YouTube answered an old one with HTTP 403 in testing); yt-dlp is now at least 2026.12.12.
- Hook titles: the ranking model's hook line is shown at the top of each short for its first 3 s (`captions.hook_s`), as a white title card; it can be edited per clip in the web editor.
- `ingest.proxy` (`BUCKCLIPS_INGEST__PROXY`): a proxy for downloads only, for servers whose IPs YouTube blocks; redacted like a key and masked in `config show`.
- `buckclips.pipeline.mark_interrupted`: a killed job no longer leaves a project looking busy forever.
- Docker: `docker compose up` runs the web app with CPU transcription (`Dockerfile`, `docker-compose.yml`).
- ADR 0029 (open core: what is open source and what the hosted product adds).

### Changed
- **Clip text fits the video, and reads less like AI.** Ranking and packaging prompts no longer assume every video is a gaming livestream: they use the detection preset (chatting = talk, game presets = gaming) or work the kind out from the title and transcript. Titles and captions avoid narration and stock AI phrases ("Mid-stream", "dive into", "game-changer"), don't invent first person or guess who is speaking, skip filler and swearing, and hashtags follow the topic (no #gaming or #livestream on a podcast). On-screen hooks get the same "say it like a person" rule. Existing projects pick up the new text on their next render (package stage v7).
- Transcription sends Whisper only the speech the voice detector found (merged across gaps under 8 s, padded by 1 s, and packed into 30 s windows so it never decodes more than before), and skips chunks with under 2 s of speech. Whisper had been decoding muted stretches too: a 10-minute video with no dialogue took 13 minutes and produced only hallucinated "Thank you." lines; now it takes 5 seconds and returns nothing.
- mlx-whisper is now installed automatically on Apple Silicon (no `--extra mac`); `uv run` no longer drops it.
- The hosted-API transcription backend checks for its key up front with an actionable message.
- `buckclips doctor` gives an exact, platform-specific libass fix (macOS: `brew install ffmpeg-full`, keg-only, found automatically) and detects a `paths.ffmpeg` pin that blocks it.
- Repetition checks are script-aware: Whisper's compression threshold is scaled for non-Latin scripts and the hallucination filter uses a script-neutral ratio, so ordinary Hindi is no longer re-decoded (3–6× faster) or dropped as a "loop".
- Gated signals (`audio.voice`) carry their active ranges, and detection baselines them on active bins only. Picks no longer cluster in stretches where the streamer talks less (signals and detect.candidates stage version 2).
- Ranking prompts state which signals were measured and which weren't (e.g. no chat replay), and that transcripts may be garbled. Models had been inventing chat reactions (detect.rank stage version 2).
- Lexicon matching treats Indic letters as word characters and folds nukta/chandrabindu spelling variants.
- The cost-confirmation prompt is documented as never blocking non-interactive runs; the budget error now mentions `--max-cost`.
- `buckclips.testing.synth`: synthetic gameplay stream and chat with known highlights for tests.

### Fixed
- **Windows consoles:** commands crashed with UnicodeEncodeError when printing "→", Hindi or emoji (the console's cp1252 code page); the CLI now writes UTF-8 and replaces what the console can't show.
- **FFmpeg without x264** (the LGPL build the desktop app bundles, or any build without GPL parts): making the analysis proxy failed with "Unrecognized option 'preset'". The proxy now uses x264, VideoToolbox, OpenH264 or MPEG-4, whichever the build has, and the render encoder also knows AMD AMF, Windows Media Foundation and OpenH264, falling back only to a software encoder the build actually has.
- Autopilot showed a Twitch channel as "name - Past Broadcasts sorted by date"; it now shows the channel's name.
- After editing and re-rendering a clip, its card and editor kept showing the old video and thumbnail until the page was reloaded; clip files now carry a version that changes with every render.
- Jobs started from a file on this computer showed the whole file path as their name in the sidebar and on Jobs; they now show the file name.
- `buckclips doctor`: with no AI key, the hint now says where to add one (Settings → API keys or `.env`) and offers the free local AI option instead.
- **Windows:** project files stored paths with backslashes, which broke the clip gallery's video links and staged downloads there; paths are now always written with `/`. ffprobe is found next to `ffmpeg.exe`, and the "ffmpeg not found" message gives the Windows install command. CI now runs the tests on Windows.
- Hashtags in Hindi and other scripts kept their letters but lost vowel signs ("गेमिंग" became "गमग"); accented Latin letters are now plain ("pokémon" → "pokemon").
- Long VODs: the full-quality clip ranges are fetched in one yt-dlp call instead of one per clip. Eighteen back-to-back calls made YouTube ask "confirm you're not a bot" after a 50-minute run; now YouTube sees one request.
- Live clips across a reconnect: a draft or window that spanned a reconnect mapped file time to stream time with one offset, so clip times and chat alignment were off by the gap; stretches now keep a piece-by-piece map (`stretch.json`).
- Found during a real internet outage while recording Twitch: the chat reader sat on a dead connection forever (now pings every minute and redials after 90 s of silence); network failures printed raw yt-dlp tracebacks twice (now "Can't reach the platform right now (network problem)", once per problem); the live summary says how much was recorded versus missed while offline.
- yt-dlp only enables the Deno JavaScript runtime by default, so with only Node installed YouTube hid formats (affects VODs too); every installed runtime (deno, node, bun, quickjs) is now passed to yt-dlp, and `doctor` says it's used.
- Live (found on a real YouTube live stream): YouTube live has no combined video+audio stream, so the recorder now reads the separate 1080p video and audio streams together (audio playlists don't declare a codec, so the non-video part is taken as audio); permanent errors (format unavailable, private, region-locked…) end the session at once instead of retrying for 5 minutes; `buckclips live` looks the stream up before creating the session folder, so bad links leave nothing behind and folders are named after the channel.
- An empty `ANTHROPIC_API_KEY=` (as in `.env.example`) counted as a key, so keyless runs attempted AI calls and fell back after errors; empty values now count as missing.
- LiteLLM's retries (rate limits, server errors) failed with "tenacity import failed": `tenacity` is now a dependency. Found in a fresh-clone test.
- First runs no longer look frozen while the speech model downloads (~1.6 GB; 9 minutes on a slow link in a fresh-clone test): the transcribe stage says it's downloading and does it up front.
- Titles no longer guess the streamer's gender or repeat the ranking's doubts ("setup thoda confusing"); `buckclips gallery --serve` stops cleanly on SIGTERM, not only Ctrl+C.
- Packaging on the GTA test stream: the title reply was cut off (budget now ~550 tokens per clip) and one failure sent every clip to the fallback (now per batch); fallback titles for romanized streams are romanized too; internal labels (`other`, `profanity`) no longer become hashtags.
- Romanized captions for long clips: 150-word batches were miscounted by the cheap model and the whole clip fell back to rules; batches are now 60 words and only a failing batch falls back (`display_source: mixed`).
- Romanized captions: the output budget was too small for real clips (~14 tokens per word), and one bad reply switched the whole run to rule-based captions. Now the budget fits, and only a missing key or spent budget falls back for the rest of the run; other failures affect just that clip.
- Workspaces store an absolute root. With the default relative `paths.workspace_root`, yt-dlp's absolute file paths made `ingest.ranges` (staged) and full-mode downloads fail with "is not in the subpath".
- LiteLLM no longer loads a `.env` on its own. On import it searched upward from its install directory and found the checkout's `.env`, so runs and tests meant to have no API key made real, paid calls. buckclips now sets `LITELLM_MODE=PRODUCTION` (which only disables that loading) and keeps loading `./.env` itself.

