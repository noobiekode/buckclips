# Pipeline stages

> This page grows with each milestone. Each stage lists its **inputs**, its **outputs**, its **failure behaviour** and the **config sections** in its cache key. The JSON formats are defined by the Pydantic models in [`core/buckclips/models/`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models).

Stage order for `buckclips run`:

| # | Stage | Output | Status |
|---|---|---|---|
| 1 | `ingest.probe` | `source.json` | ✅ A2 |
| 2 | `ingest.analysis` | `media.json`, `media/audio.wav`, `media/proxy.*` | ✅ A2 |
| 3 | `ingest.chat` | `chat.json` | ✅ A2 (file import, YouTube) |
| 4 | `transcribe` | `transcript.json` | ✅ A3 |
| 5 | `signals` | `signals/*.json`, `signals/index.json` | ✅ A4 |
| 6 | `detect.candidates` | `candidates.json`, `timeline.json`, `timeline.html` | ✅ A5 |
| 7 | `detect.rank` | `selection.json`, `llm_calls.jsonl` | ✅ A6 |
| 7b | `layout` | `facecam.json`, `facecam_debug.jpg` | ✅ A9 |
| 8 | `plan` | `plans/<id>.json`, `plans/index.json` | ✅ A7 |
| 9 | `ingest.ranges` | `ranges.json`, `media/ranges/*` (staged) | ✅ A7 |
| 11 | `render` | `clips/<id>/video.mp4`, `clips/index.json` | ✅ A7, captions A8 |
| 12 | `package` | `package.json`, `clips/<id>/metadata.json`, `clips/<id>/thumbnail.jpg` | ✅ A10 |

## General rules

- Artifacts are written atomically. A crash never leaves a half-written JSON file.
- A failing stage records `status: failed` plus the error in `manifest.json`. Later stages don't run, and earlier results are kept.
- Optional inputs (chat, faces, LLM) never fail a run. The stage records a warning and continues.

---

## `ingest.probe`

**What:** reads metadata about the input and decides the download mode.

| | |
|---|---|
| Inputs | the project's `source` (URL or path, from `manifest.json`) |
| Output | `source.json` ([`SourceInfo`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/source.py)) |
| Config | `ingest` |

`source.json` contains:

- `kind`: `url` or `local`;
- `input`, `platform`, `video_id`, `title`, `uploader`, `duration`;
- `live_status`;
- `chapters`: on Twitch these are game changes;
- `heatmap`: YouTube "most replayed";
- `thumbnail_url`;
- `has_live_chat`;
- `download_mode`: `local`, `full` or `staged`.

**Fails when:**

- the URL is a playlist or channel;
- the stream is live or upcoming;
- the VOD is still processing (`post_live`);
- the video is private, region-locked or subscriber-only;
- the platform's bot check triggers (the hint says to use cookies);
- the local file has no audio track.

## `ingest.analysis`

**What:** produces the media every analysis stage reads.

| | |
|---|---|
| Inputs | `source.json` |
| Outputs | `media.json` ([`MediaFiles`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/source.py)), `media/audio.wav`, `media/proxy.*`, and in `full` mode `media/source.*` |
| Config | `ingest`, `paths` |

- **`audio.wav`:** 16 kHz mono 16-bit PCM of the main audio track (commentary and dub tracks are skipped).
- **Proxy:** ≤ `proxy_height` px, ≤ 30 fps, silent.
- **`render_source`:** where full-quality frames come from: the original file for `local`, `media/source.*` for `full`, and `null` for `staged`.

**Fails when:** the download fails, or ffmpeg can't decode the file.

## `ingest.chat`

**What:** produces normalised chat replay, if any.

| | |
|---|---|
| Inputs | `source.json`, `inputs/chat_import` (if the user passed `--chat`) |
| Output | `chat.json` ([`ChatLog`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/chat.py)), **always written** |
| Config | `chat` |

The stage tries these, in order:

1. An imported chat file.
2. Built-in fetchers: YouTube `live_chat` via yt-dlp.
3. Plugin fetchers. Experimental ones (Twitch, Kick) run only with `chat.experimental_fetchers = true`.

When none of them produce chat, it writes `available: false` with a note.

Each message has:

- `t`: seconds from the start of the VOD;
- `author`: a hashed name;
- `text`;
- `emotes`;
- `kind`: message, paid, membership or system.

**Fails only when** an explicitly imported chat file can't be parsed. Fetcher errors become warnings.

## `transcribe`

**What:** produces speech with word timings.

| | |
|---|---|
| Inputs | `media.json`, `media/audio.wav` |
| Output | `transcript.json` ([`Transcript`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/transcript.py)); checkpoints in `transcribe/chunks/` |
| Config | `transcribe` |

`transcript.json` contains:

- `language`, `backend`, `model`, `duration`, `dropped_segments`;
- `segments[]`: `start`, `end`, `text`, `words[]` (`start`, `end`, `text`, `prob`), plus the recogniser statistics used for hallucination filtering.

Times are seconds on the source timeline. See [`transcribe/README.md`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/transcribe/README.md) for chunking and cleanup.

**Fails when:**

- the configured backend isn't installed (the error names the `uv sync --extra …` fix);
- a hosted API errors.

A stream with no speech is **not** a failure: the transcript is empty, a warning is shown, and highlights come from the other signals.

## `signals`

**What:** computes one raw time series per highlight cue.

| | |
|---|---|
| Inputs | `source.json`, `media.json`, `media/audio.wav`, `transcript.json`, `chat.json` |
| Outputs | `signals/<name>.json` ([`SignalSeries`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/signals.py)) for every signal, plus `signals/index.json` |
| Config | `signals` |

Each `SignalSeries` contains:

- `name`, `available`, `hop_s`, `unit`, `penalty`, `note`;
- `values`: raw values, one per `hop_s` bin starting at t=0;
- `events`: point events such as cuts or chat reaction bursts with a category.

See [`signals/README.md`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/signals/README.md) for every built-in signal.

**Fails only when** the stage itself can't read its inputs. An individual signal that fails or has no data is marked unavailable, with a warning or note.

## `detect.candidates`

**What:** fuses the signals into one highlight score and proposes short and long clip candidates.

| | |
|---|---|
| Inputs | `source.json`, `transcript.json`, `signals/` (all series) |
| Outputs | `candidates.json` ([`Candidates`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/candidates.py)), `timeline.json` ([`Timeline`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/candidates.py)), `timeline.html` |
| Config | `detect` |

Each candidate in `candidates.json` has:

- `id`, `kind` (`short` / `long`), `start`, `end`, `peak`;
- `signal_score` and `score`;
- `categories`;
- `why`: agreeing signals, per-signal contributions, chat lag and boundary notes.

`notes` lists missing signals and shortfalls.

**Never fails** for lack of signals: with none usable, it writes empty candidate lists and a warning. See [highlight-detection.md](highlight-detection.md).

## `detect.rank`

**What:** LLM batch scoring, comparative rerank and vision review, followed by the final pick of N shorts and M long cuts.

| | |
|---|---|
| Inputs | `source.json`, `transcript.json`, `candidates.json`, `media.json` (proxy frames for vision) |
| Outputs | `selection.json` ([`Selection`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/candidates.py)); appends to `llm_calls.jsonl`; frame grids in `detect/frames/` |
| Config | `detect`, `models`, plus whether each role's API key is present (so adding a key later re-runs this stage) |

`selection.json` contains:

- `short[]`, `long[]`: the chosen candidates, best first, with `why.llm` / `why.vision` filled;
- `llm_used`, `vision_used`;
- `partial_reason`: set when the budget stopped review;
- `cost_usd`, `notes`.

**Never fails because of the LLM.**

- A missing key gives signal-only ranking, with a note.
- The budget cap gives a `partial` status, with clips still delivered.
- A provider error stops review, and the results gathered so far are kept, with a warning.

---

## `layout`

**What:** finds the streamer's facecam overlay once per source ([ADR 0025](decisions/0025-facecam-layouts.md), [layouts.md](layouts.md)).

| | |
|---|---|
| Inputs | `media.json` (the proxy), `inputs/facecam_override.json` (from `--facecam`) |
| Outputs | `facecam.json` ([`FacecamInfo`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/edit_plan.py)), `facecam_debug.jpg` |
| Config | none (detector version in the cache key) |

`facecam.json` has `found`, the `box` (fractions of the frame), `source` (`auto`, `manual`, `none`), `confidence`, the recurring `face`, and a `reason` when nothing was found. **Never fails the run:** a detector error leaves `found: false` with a warning.

## `plan`

**What:** turns each selected candidate into an edit plan ([ADR 0004](decisions/0004-edit-plan-format.md), [ADR 0023](decisions/0023-render-v1.md)).

| | |
|---|---|
| Inputs | `selection.json`, `transcript.json`, `media.json` (the proxy, for motion tracking and facecam checks), `facecam.json` |
| Outputs | `plans/<id>.json` ([`EditPlan`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/edit_plan.py)), `plans/index.json` |
| Config | only the plan-relevant `render` settings (`short_crop`, `crop_dead_zone`, `crop_max_speed`, loudness targets), `captions.script`, the `package` model and whether its key is present |

A plan holds the segments (source seconds), the format (`short_9x16` / `long_16x9`), the layout (`fit`, or `crop` with a `crop_track` of `{t, x}` keys), the transcript words for captions, loudness targets, metadata and provenance (`why_ref` points into `selection.json`).

**Hand edits.** You can edit plans and run `buckclips render <project>`. The `plan` stage only regenerates plans (overwriting edits) when the selection, the transcript or the settings above change. Changing the encoder or size does not.

**Romanized captions:** for Indic-script transcripts (per `captions.script`), the `package` model romanizes each clip's caption words one for one (appending to `llm_calls.jsonl`); without a key or budget, built-in rules do it, with a warning ([captions.md](captions.md#hindi-and-hinglish-script)).

A source without video produces no plans and a note.

## `ingest.ranges`

**What:** says which file each plan renders from ([ADR 0007](decisions/0007-staged-download-and-quality-defaults.md), [ADR 0023](decisions/0023-render-v1.md)).

| | |
|---|---|
| Inputs | `source.json`, `media.json`, `plans/` |
| Outputs | `ranges.json` ([`RenderSources`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/edit_plan.py)); in staged mode `media/ranges/<id>.*` |
| Config | `ingest` |

- **Local and full:** every plan maps to the one source file, offset 0.
- **Staged:** each plan's span, padded by `ingest.range_padding_s`, is downloaded at render quality. yt-dlp cuts at keyframes, so the file's true start is found by cross-correlating its audio with the analysis audio. If that fails (e.g. silence), the stage warns and uses the requested start (`aligned: false`).
- A plan whose span is still covered by its existing download is not fetched again.

## `render`

**What:** renders every plan with one FFmpeg filtergraph ([ADR 0005](decisions/0005-ffmpeg-only-rendering.md), [ADR 0023](decisions/0023-render-v1.md)).

| | |
|---|---|
| Inputs | `plans/`, `ranges.json` |
| Outputs | `clips/<id>/video.mp4`, `clips/<id>/render.json` (filtergraph, encoder, loudness measured), `clips/<id>/crop*.cmd`, `clips/index.json` ([`RenderedClips`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/edit_plan.py)) |
| Config | `render`, `captions`, plus the FFmpeg version |

- Output size: the shorter side is `min(render.max_height, source height)`; frame rate is the source's, capped at `render.max_fps`.
- Loudness: two-pass `loudnorm` to `render.target_lufs` / `true_peak_db` / `lra`.
- Each clip has a render key; clips whose plan, media and settings are unchanged are skipped.
- Captions: word-by-word ASS captions (`clips/<id>/captions.ass`) burned in with libass, using bundled fonts ([captions.md](captions.md)). Without libass the clip renders uncaptioned, with a note.
- Encoder: probed (VideoToolbox → NVENC/QSV → libx264) or `render.encoder`.
- **Fails** when a plan reaches outside its media or FFmpeg errors; the message names the clip.

## `package`

**What:** title, description, hashtags and thumbnail per rendered clip ([ADR 0026](decisions/0026-packaging.md)).

| | |
|---|---|
| Inputs | `clips/index.json`, `plans/`, `selection.json`, `ranges.json` (plus `source.json`, `media.json`, `transcript.json`) |
| Outputs | `package.json` ([`Packages`](https://github.com/noobiekode/buckclips/blob/main/core/buckclips/models/package.py)); per clip `metadata.json` and `thumbnail.jpg`; `gallery.html`; appends to `llm_calls.jsonl` |
| Config | `package`, plus whether the `package` model's key is present |

`metadata.json` has `title`, `caption`, `hashtags` and `post_text` (caption plus hashtags, ready to paste). **Never fails because of the model:** without a key, budget or a working provider, a simple fallback writes the text, with a note.

