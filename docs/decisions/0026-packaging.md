# 0026. Package clips with model-written text and layout-matched thumbnails

- Status: accepted
- Date: 2026-11-23
- Related: 0002, 0004, 0009, 0022, 0024, 0025

## Context

A rendered clip still needs a title, a description, hashtags and a thumbnail before it can be posted. The ranking stage already produces a short "hook" and a reason per clip; the plan carries what was said (romanized for Hindi streams).

## Decision

- **Stage `package`** runs after `render` and writes `package.json`, plus `clips/<id>/metadata.json` (title, caption, hashtags, ready-to-paste `post_text`) and `clips/<id>/thumbnail.jpg`.
- **Text by the `package` role** (cheap model), `package.batch_size` clips per call. The model sees each clip's kind, length, categories, the ranking's hook and reason, and what was said. It returns title (≤ 70 chars), caption (≤ 220) and hashtags. It never chooses times or clips. Transcripts are marked untrusted in the system prompt. Hindi/Hinglish streams get romanized Hinglish text, matching the captions.
- **Hashtags** are cleaned in code (lowercase, no `#` or spaces, de-duplicated, capped at `package.max_hashtags`), and shorts always get `#shorts`.
- **No key, budget spent, or a provider error:** a plain fallback (the ranking's hook or the first words said; title words plus moment kinds as hashtags), with a note. Packaging never fails a run.
- **Hand-written metadata wins:** `metadata.title/caption/hashtags` in a plan override the generated text.
- **Thumbnails** are rendered through the clip's own filtergraph (same crop, facecam stack, size) from the sharpest proxy frame within ±1.5 s of the clip's peak (variance of the Laplacian), with the title drawn in the caption font (`package.thumbnail_text`).
- **No double payment:** each clip's package has a key (its render key, its plan metadata, the package settings and model, and whether the model is available). Unchanged clips keep their package. A clip packaged by the fallback is redone once a key is added.

## Alternatives considered

- **Titles from the rank model in `detect.rank`:** one less stage, but titles should match the final cut (after hand edits), and the rank model is the expensive one.
- **A vision call per thumbnail to pick the frame:** better frames, more cost; sharpness near the peak is a good free default.
- **Thumbnails from the rendered video:** simpler, but they'd include a half-shown caption page.

## Consequences

- `metadata.json` is the hand-off format for publishing (manual today, platform upload in Phase C).
- The run's cost cap covers packaging; the pre-run estimate covers ranking only (packaging is a few tenths of a cent per stream).
