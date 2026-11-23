# `buckclips.package`

**Job:** everything needed to post a rendered clip: title, description, hashtags and a thumbnail ([ADR 0026](../../../docs/decisions/0026-packaging.md)).

## Public interface

| Name | What it does |
|---|---|
| `PACKAGE` | Stage `package`: rendered clips → `package.json`, `clips/<id>/metadata.json`, `clips/<id>/thumbnail.jpg`. |
| `text` | Prompt and schema for the `package` model, hashtag cleaning, the no-key fallback. |
| `thumbnail.sharpest_time(...)` | The sharpest proxy frame near a clip's peak. |
| `thumbnail.render_thumbnail(...)` | One frame through the clip's own layout, with the title drawn on it. |

## Rules

- The model only writes text; it never picks times or clips (AGENTS.md rule 4).
- Hand-written `metadata` in a plan always wins over generated text.
- Packages are keyed per clip; unchanged clips are never sent to the model again.
