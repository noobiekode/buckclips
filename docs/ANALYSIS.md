# Phase 1 Analysis: Gaming-Aware AI Clipper

Status: **approved 2026-11-19.** Decisions on the open questions are recorded as ADRs in [`decisions/`](decisions/README.md); the questions below are kept for history.
Date: 2026-11-19

This document covers four things:
- what we should avoid;
- a review of the proposed architecture;
- the design of the gameplay highlight scorer;
- a phased roadmap.

Open questions are collected at the end.

---

## 1. Pitfalls we will avoid

**Ingest**
1. **Downloading whole multi-hour VODs at full resolution.** Use an audio/proxy-first staged download.
2. **Pinning yt-dlp with no update path.** It breaks often. Pin `yt-dlp` + `yt-dlp-ejs` together, and ship `doctor` and `update-downloader` commands that report versions.
3. **Bot checks on YouTube.** Expose a cookies-from-browser setting. Cookies can sometimes *cause* UNPLAYABLE errors, so try with cookies and then without.
4. **Codec surprises.** AV1 and HEVC can crash decoders. Prefer H.264 and normalise once into an analysis proxy.
5. **Wrong audio track.** A download can pick an auto-dub or audio-description track. Select the original-language track explicitly.

**Transcription**

6. **Whisper hallucinating over music or game audio.** Use a VAD, `condition_on_previous_text=False`, and drop segments with no speech or a high compression ratio.
7. **Looking hung on first run.** CPU Whisper can look frozen. Log each phase and report progress.

**Detection**

8. **Single-shot full-transcript prompts.** They don't fit 6-hour streams. Window, shortlist, then rerank.
9. **Trusting LLM timestamps.** Snap to words, sentences and scene cuts in code.
10. **Prompt-only rules.** Enforce counts, durations and overlap in code, and validate every response.

**Render**

11. **Python frame loops for rendering.** They are slow on a Mac and drift A/V. Use one ffmpeg filtergraph per clip, with `sendcmd` or expressions for motion.
12. **Forcing 30 fps.** Gaming is 60 fps. Keep the source fps (cap at 60).
13. **Shared temp filenames.** They force one job at a time. Use a per-job work dir from day one.
14. **Paths in ffmpeg filters.** Escape `:` and `'` and `,`, or better, write ASS and `sendcmd` files with safe generated names.
15. **Variable-frame-rate (VFR) OBS and Twitch captures.** Never convert frame index to seconds assuming constant fps. Use pts and timestamps everywhere.

**Layout**

16. **Facecam detector locking onto in-game faces or cutscene characters.** Require temporal stability plus a rectangle border plus a corner prior. Detect **once per VOD** and cache it, and allow a manual override.
17. **Camera jitter.** Use a deadzone, jump confirmation and a time-based spring rather than px/frame. Snap on scene cuts.

**Captions**

18. Caption vibration, mixed-font glyphs and tofu emoji.

**Server**

19. **Duplicate pipeline code in the CLI and the worker.** The two copies drift apart. Keep one `run_pipeline()` with progress callbacks.
20. **Monolithic files.** Enforce module boundaries and keep READMEs per module.

**Licensing**

21. AGPL and noncommercial contamination: keep the dependency tree permissive.

---

## 2. Architecture review

**Overall I agree.** The monorepo, JSON artifacts per stage, the JSON edit plan rendered by FFmpeg, adapters behind interfaces, LiteLLM, pluggable ASR, encoder auto-detection and MIT all hold up against the pitfalls above. I propose these changes:

### 2.1 Changes to `core/` modules

```
core/buckclips/
  models/      # NEW: all Pydantic artifact + edit-plan schemas (single source of truth, versioned)
  pipeline/    # NEW: workspace, stage registry, runner, cache keys, progress events
  media/       # NEW: ffprobe, decoding/sampling, encoder probe, filter escaping (shared by many stages)
  ingest/      # sources: yt-dlp, local file; chat: youtube, twitch, kick (own fetchers)
  transcribe/
  signals/     # one file per signal, common Signal interface
  detect/      # candidates → rerank(LLM) → vision review → boundaries → plans
  layout/
  render/      # ffmpeg graph builder, captions(ASS), encoders
  package/     # RENAMED from publish/: title, caption, hashtags, thumbnail
  publish/     # LATER: platform uploaders (kept separate, off by default)
  providers/   # LiteLLM wrapper, validation, repair loop, run metadata
  adapters/    # storage / db / queue interfaces + local impls
```

- **`models/` and `pipeline/` as first-class modules.** Every stage is a function `(workspace, config) -> artifact` registered with the runner. The runner writes a manifest recording each stage's input hashes, config hash, tool versions and status.
  - Re-running a stage alone becomes trivial, and caching becomes correct: changing the caption style re-renders only.
  - The CLI and the worker both call the same runner, which avoids pitfall 19.
- **`media/`.** ffprobe, frame sampling, encoder probing and filter escaping are needed by signals, layout, render and package alike. Without a shared module they get duplicated.
- **Rename `publish` → `package`** for metadata and thumbnails. "Publish" should mean uploading to platforms, which is a later, opt-in feature with safety limits.
- **Python package name.** Proposed `buckclips` in a `core/` folder (uv workspace member). Final name: Q1.

### 2.2 Staged ingest (new)

| Stage | What it fetches | Why |
|---|---|---|
| `ingest.probe` | Metadata only | Duration, `live_status`, chapters, heatmap. Fail fast. |
| `ingest.analysis` | Audio (16 kHz) + **low-res proxy** (≤480p, keeping fps) | Enough for transcription, signals, facecam detection and vision stills. |
| `ingest.chat` | Chat replay, separately | Optional |
| `ingest.ranges` | **Selected ranges** at full quality (≤1080p60), ±10 s padding, after detection | For render |

- **Short VODs:** a single full download is simpler. Policy: `download_mode = auto | full | staged`. `auto` chooses staged above about 45 minutes.
- **Local files** skip downloading: the proxy is a transcode and ranges read the original.

### 2.3 Chat ingest

Chat is a *source adapter*, separate from video sources:
- **YouTube:** via yt-dlp.
- **Twitch:** VOD comments through Twitch's public GraphQL endpoint. This is an **undocumented API**: it may break or violate ToS (Q5). It is isolated behind the adapter, and the pipeline works without it.
- **Kick:** its replay API, which is also undocumented.
- **Manual file:** a user-supplied chat file such as a TwitchDownloader JSON export, as a supported escape hatch.

All of these normalise to `ChatMessage{t, author_hash, text, emotes[], kind}`.

### 2.4 Server, queue and web

- **Queue:** a single **SQLite-backed job table** polled by an in-process worker, rather than a purely in-memory queue, so jobs survive restarts. The `Queue` interface lets a Redis adapter slot in later.
  - Downloads, transcription and FFmpeg run in **child processes** so cancellation actually kills work (yt-dlp FFmpegFD and Whisper can't be interrupted cooperatively).
- **Web: Next.js built as a static export**, served by FastAPI. Local users run one process (`buckclips serve`), with no Node needed at runtime when using a release build. The hosted product can still deploy Next.js separately.
- **Live updates:** SSE plus a polling fallback.

### 2.5 Keeping the hosted version separate

Adapters and providers are discovered through **Python entry points** (`buckclips.storage`, `buckclips.queue`, `buckclips.signals`, …). The private repo ships a package registering `s3`, `postgres`, `redis`, billing hooks and so on, without forking core. Core contains no auth or billing concepts at all. Jobs carry an opaque `owner_id` string.

### 2.6 Rendering and acceleration

- **Rendering:** one FFmpeg filtergraph per clip; no Python frame loop. Motion comes from `sendcmd` / expression keyframes.
- **Decode:** `-hwaccel videotoolbox` on macOS. Test-encode encoder probes, ordered as:
  1. `h264_videotoolbox` (or `hevc_videotoolbox`)
  2. NVENC
  3. libx264

  Results are cached per machine with a TTL, and a temporary probe failure is not cached as "no".
- **ASR backends:**
  - `mlx-whisper` (large-v3-turbo) on Apple Silicon
  - `faster-whisper` on CUDA or CPU
  - hosted APIs via LiteLLM's transcription support (OpenAI, Groq, Deepgram)

  All normalise to one `Transcript` model with word timings.
- **Face detection:** MediaPipe or OpenCV YuNet (permissive licences), no ultralytics.

### 2.7 Tooling

- Python 3.11+.
- **uv** workspace.
- ruff and mypy (strict on `core/models`).
- pytest, with a tiny synthetic fixture video generated by ffmpeg lavfi in CI so no copyrighted media is in the repo.
- pnpm for `web/`.
- MIT licence.

---

## 3. Gameplay highlight scorer: detailed design

### 3.1 Overview

```mermaid
flowchart LR
  A[audio.wav] --> S1[loudness / onset / scream]
  P[proxy.mp4] --> S2[motion + scene cuts]
  P --> S3[static/menu/BRB detector]
  T[transcript.json] --> S4[transcript cues]
  C[chat.jsonl] --> S5[chat velocity + emotes]
  M[metadata] --> S6[heatmap / viewer clips / chapters]
  S1 & S2 & S3 & S4 & S5 & S6 --> TL[timeline.parquet<br/>all signals @ 2 Hz, normalized]
  TL --> F[fusion score]
  F --> CS[candidate spans<br/>short + long]
  CS --> R[LLM text rerank<br/>closed choices]
  R --> V[LLM vision review<br/>contact sheets]
  V --> B[boundary snapping]
  B --> EP[edit plans + why.json]
```

Stage breakdown:
- **`signals`** produces one `signals/<name>.json` per signal: a series sampled at 2 Hz plus raw events.
- **`detect`** fuses the signals, generates candidates and calls the LLM.

### 3.2 Signals

Each signal produces a raw series `x(t)` at 2 Hz on the source timeline, plus `available: bool` and a confidence value.

| Signal | How | Notes |
|---|---|---|
| `audio.loudness` | Momentary loudness from EBU R128 (400 ms window), using ffmpeg `ebur128` or numpy on 16 kHz mono | The core "something happened" signal |
| `audio.onset` | Spectral flux on the mixed track | Gunshots, explosions, impacts |
| `audio.voice_excitement` | Loudness × high spectral centroid in the voice band (300–3000 Hz) while VAD says speech | Screams and yelling. MVP uses this heuristic; a laughter/scream classifier comes later. |
| `video.motion` | Mean absolute frame difference on 160 px greyscale at 4 fps | High = action |
| `video.cuts` | Scene-cut density (PySceneDetect, adaptive) | Deaths, respawns and replays often cut |
| `video.static` | Long low motion + low audio, or a near-constant frame | **Penalty**: menus, loading, BRB, AFK |
| `transcript.cues` | Lexicon hits (hype, profanity, "no way", "let's go", "clip that"), laughter tokens, `!`, speech-rate spikes vs the streamer's own baseline | Lexicon is a YAML file, per language |
| `chat.velocity` | Messages per second, **unique chatters** per second (resists spam) | Only when chat is available |
| `chat.hype` | Emote and lexicon hits (KEKW, LUL, POG, OMEGALUL, W/L, "???", "CLIP IT"), bucketed by emotion: funny / hype / shock / fail | The emotion buckets later feed the clip *type* |
| `external.heatmap` | YouTube most-replayed | Sparse; low weight |
| `external.viewer_clips` | Twitch Helix clips with `vod_offset` (optional Twitch app credentials) | Strong crowd signal |
| `external.chapters` | Game changes and chapters | Boundaries only, not score |

### 3.3 Normalisation

Streams vary wildly in volume, chat size and motion, so every series is normalised against **its own stream**:

```
z(t) = (x(t) - rolling_median(x, 10 min)) / (1.4826 * rolling_MAD(x, 10 min) + eps)
s(t) = clip(z(t), 0, 6) / 6        # only positive excursions count; capped so one outlier can't dominate
```

The median and MAD give a robust z-score. A 10-minute rolling baseline adapts to quiet lobbies versus loud matches.

**Chat lag.** Chat reacts several seconds *after* the event: broadcast latency plus reading and typing time. We estimate the lag per VOD by cross-correlating `chat.velocity` with `audio.loudness` peaks over a −30…0 s lag range. We take the argmax, clamp it to 2–15 s and default to 6 s, then shift the chat series earlier by that amount. The estimated lag is logged.

### 3.4 Fusion

```
excite(t) = Σ_i w_i · s_i(t) / Σ_{i available} w_i            # weights renormalised over available signals
agree(t)  = count_i[s_i(t) > 0.5] ≥ 2 ? (1 + β·(count-1)) : 1  # co-occurrence bonus, β≈0.15
H(t)      = gaussian_smooth(excite(t) · agree(t), σ = 2 s) · (1 - w_static · static(t))
```

- **Renormalising over available signals** means a VOD with no chat isn't penalised.
- **The agreement bonus** rewards moments where independent signals agree, such as a loud audio peak plus a chat spike plus a cut. This is the strongest guard against false positives like a loud ad or someone yelling at a pet.
- **Default weights** (configurable). Proposed presets: `default`, `fps`, `moba`, `horror`, `chatting`.

  | audio.loudness | audio.onset | voice_excitement | video.motion | video.cuts | transcript.cues | chat.velocity | chat.hype | viewer_clips | heatmap |
  |---|---|---|---|---|---|---|---|---|---|
  | 1.0 | 0.5 | 1.0 | 0.4 | 0.3 | 0.8 | 1.2 | 1.0 | 1.5 | 0.5 |

### 3.5 Candidate generation (no LLM)

**Short clips (15–90 s).**
1. Peak-pick `H(t)` with non-maximum suppression (minimum gap 45 s), taking the top `K = 3 × target_count`.
2. For each peak at `p`:
   - **Pre-roll** (build-up matters in gaming): walk back from `p` to the most recent "calm" point, where `H` drops below 30% of the peak. Cap the walk at 25 s.
   - **Post-roll** (the reaction): walk forward until `H` decays and speech pauses. Cap it at 20 s past the last sustained activity.
3. **Snap boundaries in priority order**, within ±3 s:
   1. scene cut;
   2. silence gap of 0.3 s or more;
   3. sentence end;
   4. word boundary (so we never cut mid-word).
4. Clamp to 15–90 s. If a span exceeds 90 s, keep the sub-window with the highest integral of `H`.
5. Candidate score: `peak_H · 0.6 + mean_H · 0.4`.

**Long clips (5–10 min, coherent segments).** These are about the shape of a whole segment, not a single peak.

1. **Segment the stream into "episodes"** using change points from:
   - chapters (Twitch game changes);
   - `video.static` stretches (menu, loading, lobby between matches/rounds);
   - long silence or AFK gaps;
   - transcript topic shifts (embedding similarity drops between adjacent 60 s blocks);
   - scene-cut density regime changes.
2. Merge neighbouring episodes until each is 5–10 min, never crossing a strong boundary (game change or menu).
3. Score each episode with three terms:
   - **intensity:** mean of the top-20% values of `H`;
   - **arc:** the peak should fall in the latter half (rising action), with a bonus for a decisive end such as a win/loss screen or a chat spike near the end;
   - **coverage:** the share of time with active speech or action. Long stretches of dead air are penalised.
4. Boundaries are trimmed to clean starts and ends: the first speech or action after a menu, and the last reaction before the next menu.

### 3.6 LLM text rerank (providers via LiteLLM; Claude by default)

The input is one compact card per candidate:
- the transcript excerpt (with ±20 s of context);
- signal summaries, e.g. "chat 7.4× baseline, mostly KEKW (funny); loudness z=4.1; 3 scene cuts; 2 viewer clips";
- the game title or category if known.

There are two stages:
1. **Score in batches.** Every candidate gets a 0–100 score with the full range used.
2. **Comparative rerank** of the global top `2 × target`, in one call, so scores are comparable.

The output is schema-validated, with a repair loop. For each candidate the LLM returns:
- `keep` (bool);
- `score` (0–100);
- `category`: closed enum — clutch, fail, funny, rage, wholesome, skill, story, reaction, other;
- `boundary_adjust`: a **closed choice**, not free timestamps:
  - start: earlier_5s, as_is, later_5s, or "start at transcript line N";
  - end: as_is or "end after line M";
- `hook_line` and `reason`.

**The LLM never invents timestamps.** It chooses among line IDs, and code converts them to times. This removes pitfall 9 at the source.

### 3.7 LLM vision review (top `1.5 × target` only, to cap cost)

- **Frames:** 8–12 stills from the full-quality range around the peak (−8 s … +8 s, denser near the peak), arranged as **2 contact sheets** at about 1024 px, each tile labelled with its timestamp.
- **Closed questions:**
  - "What best describes these frames?": combat/action, death/fail screen, victory/score screen, menu/loading/lobby, cutscene, talking/just-chatting, BRB/offline, other.
  - "Is something visually notable happening?": yes / no / unclear.
  - "Which tile does the action begin on?": a tile index.
- **Decision:** a menu, loading or BRB verdict is a hard reject. "Action begins at tile i" can move the start earlier. A victory or death screen near the end adds an "arc" bonus.

### 3.8 Final score and "why" logging

```
final = 0.45·signal_score_norm + 0.40·llm_score/100 + 0.15·vision_bonus   (weights configurable)
```

Every clip writes `why.json` with:
- each signal's contribution at the peak (raw value, z, weight, product);
- the agreement count and the chat lag used;
- the LLM category, score and reason, plus the provider run metadata;
- the vision verdict;
- boundary decisions such as "start snapped −1.8 s to scene cut".

`buckclips explain <clip>` prints this, and `buckclips timeline` writes a self-contained HTML plot of every signal with the chosen clips marked. This plot is the main tool for tuning weights.

### 3.9 Tuning and evaluation

- Weights and lexicons live in `config/scoring/*.yaml`, with genre presets selectable per run.
- **Weak labels for free:** Twitch viewer clips and the YouTube heatmap act as ground truth for offline tuning. `scripts/eval_scorer.py` reports precision@k of candidate peaks against labelled moments on a small set of public VODs (the user supplies the URLs; we commit none).
- Unit tests feed synthetic signal arrays to check normalisation, lag estimation, NMS, snapping and long-segment merging. No video is needed.

---

## 4. Roadmap

Each milestone is a series of small, working commits with docs and tests in the same commit.

### Phase A: MVP CLI (`buckclips run <url|file>`)

| # | Milestone | Done when |
|---|---|---|
| A0 | Scaffold | uv workspace, `core/` + `cli/`, ruff/mypy/pytest, CI, LICENSE, NOTICE, README skeleton, CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, CHANGELOG, `.env.example`, CLAUDE.md/AGENTS.md, issue/PR templates, `docs/` skeleton, ADRs 0001–0006 (monorepo, LiteLLM, artifact pipeline, edit plan, ffmpeg-only render, licensing policy), and the content-rights notice |
| A1 | `models` + `pipeline` + `media` | Workspace and manifest, stage runner with cache keys, ffprobe, encoder probe (`buckclips doctor` shows ffmpeg, encoders, JS runtime, yt-dlp version) |
| A2 | `ingest` | yt-dlp probe/analysis/ranges in a killable child process, local files, YouTube chat, normalised `Source` + `ChatLog` artifacts |
| A3 | `transcribe` | mlx-whisper, faster-whisper and API backends, VAD, hallucination filter, word timings |
| A4 | `signals` | Audio, motion, cuts, static, transcript cues, chat; `timeline.parquet`; `buckclips timeline` HTML |
| A5 | `detect` (no LLM) | Fusion, short + long candidates, snapping, NMS, `why.json`, plus unit tests on synthetic data |
| A6 | `providers` + LLM rerank + vision | LiteLLM wrapper, validation and repair, token preflight, run metadata, rerank + vision review |
| A7 | `render` v1 | Edit plan → ffmpeg: cut, 16:9 long export, 9:16 centre/motion crop, loudnorm, hardware encoders; end-to-end on the synthetic sample |
| A8 | Captions | ASS karaoke styles, font registry and fallback, safe-area placement; romanized captions for Indic-script transcripts (`captions.script`, ADR 0022) |
| A9 | `layout` | Facecam detection (face + rectangle border + stability), stacked and inset templates, `--facecam x,y,w,h` override, `--debug-layout` |
| A10 | `package` | Title, caption, hashtags (one LLM call per clip, batched), thumbnail (peak frame + face sharpness + text) |
| A11 | Twitch + Kick chat | Adapters isolated behind an interface, plus Twitch viewer-clips signal (optional credentials) |
| A12 | v0.1.0 | README GIF, quickstart under 5 minutes verified on a clean Mac, troubleshooting doc |

### Phase B: Server + Web
- **B1:** FastAPI, a SQLite job table with an in-process worker, SSE progress, and storage/db/queue interfaces with local adapters.
- **B2:** Next.js dashboard: paste a link, watch jobs with per-phase ETAs, browse clips, and inspect the timeline and "why". Show the detected spoken language with a selector, which re-transcribes when changed (ADR 0021), and the caption script choice (ADR 0022).
- **B3:** Docker image, plus docs for an NVIDIA deploy.

### Phase C: Editor and extras
- **C1:** Edit-plan editor: trim, layout switch, facecam box drag, caption edits, re-render.
- **C2:** AI edits as typed ops.
- **C3:** Platform upload (YouTube, TikTok) with safety limits.
- **C4:** Clip-type presets and hook overlays.
- **C5:** MkDocs Material site.
- **C6:** Postgres, Redis and S3 adapters (open source, since they are generic).

---

## 5. Open questions

1. **Name.** The repo folder is `buckclips`. Is that the product and package name (`pip install buckclips`, CLI `buckclips`)?
2. **Disk and quality defaults.** Is staged download (audio/proxy first, then full-quality ranges) acceptable as the default above about 45 minutes? What is the default maximum render resolution: 1080p60?
3. **LLM cost and defaults.** Which Claude models should be the defaults? My suggestion is a cheaper, fast model for the batch scoring and per-clip metadata, and a stronger model for the comparative rerank and vision. Should there be a per-run cost cap, e.g. stop above $X, with an estimate shown before running?
4. **Twitch and Kick chat.** Both need **undocumented** endpoints, which are fragile and possibly against ToS. Ship them as opt-in adapters with a warning, support only manual chat-file import, or skip them?
5. **Twitch Helix viewer clips.** These need a free Twitch app client ID and secret. Is it OK to make them an optional `.env` setting?
6. **Platforms.** macOS Apple Silicon is first-class and Linux/NVIDIA second. Is Windows in scope for v0.1?
7. **Caption languages.** English only for v0.1, or multilingual transcription and captions from the start? The transcript lexicons are per language.
8. **Platform uploading.** I've put it in Phase C, opt-in. Is that fine, or do you want it in the MVP?
9. **Web delivery.** Is a static-export Next.js served by FastAPI (one local process) OK, given the hosted product may deploy Next.js separately?
10. **Sample media for end-to-end tests.** I'll generate synthetic test videos with ffmpeg for CI. For realistic checks, do you have a short gaming clip you have rights to, which can stay uncommitted?
