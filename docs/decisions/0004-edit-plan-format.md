# 0004. Represent every clip as a declarative edit plan

- Status: accepted
- Date: 2026-11-19

## Context

Users (and later the web editor) need to adjust clips without re-running detection. Letting the LLM's JSON act as the plan, or keeping edits as ad-hoc sidecars, makes hand edits fragile.

## Decision

- Every clip is an `EditPlan` (Pydantic model, `schema_version`), containing:
  - `segments`: ordered source ranges in **source seconds** (float);
  - `format`: `short_9x16` or `long_16x9`;
  - `layout`: kind plus parameters, e.g. facecam rectangle or crop centre track;
  - `captions`: style id, plus words carried from the transcript in source time;
  - `audio`: loudness target;
  - `hook` (optional text overlay);
  - `metadata`: title, caption, hashtags;
  - `provenance`: a pointer to the "why" record.
- The renderer is a pure function: `EditPlan + source media -> output file`.
- Times live on the **source timeline**, so trimming or reordering segments carries captions along automatically.
- LLMs never write an edit plan directly. They return typed choices, which code validates and converts.

## Alternatives considered

- **Render-time options only (no plan file).** Edits would require re-detection.
- **An NLE interchange format** (OTIO, FCPXML). Overkill for MVP; we can export to OTIO later.

## Consequences

- The editor (Phase C) only manipulates `EditPlan` JSON.
- Plans can be hand-edited and re-rendered with `buckclips render --plan`.
