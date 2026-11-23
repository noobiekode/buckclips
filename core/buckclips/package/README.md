# `buckclips.package`

**Job:** everything needed to post a rendered clip: title, description, hashtags and a thumbnail ([ADR 0026](../../../docs/decisions/0026-packaging.md)).

## Public interface

| Name | What it does |
|---|---|
| `PACKAGE` | Stage `package`: rendered clips → `package.json`, `clips/<id>/metadata.json`, `clips/<id>/thumbnail.jpg`. |
| `text` | Prompt and schema for the `package` model, hashtag cleaning, the no-key fallback. |
| `thumbnail.sharpest_time(...)` | The sharpest proxy frame near a clip's peak. |
| `build_gallery(ws)` | Writes `gallery.html`: every clip playable, with title, description, hashtags, "why this clip" and copy buttons. Self-contained, relative links only. |
| `build_live_gallery(ws)` | The same page for a live session: your clips, AI picks, drafts (with status), link to the best-of. |
| `serve.make_server(root, port)` | A read-only 127.0.0.1 file server with HTTP range support, for `buckclips gallery --serve` (browsers need ranges to seek in videos). |
| `thumbnail.render_thumbnail(...)` | One frame through the clip's own layout, with the title drawn on it. |

## Rules

- The model only writes text; it never picks times or clips (AGENTS.md rule 4).
- Hand-written `metadata` in a plan always wins over generated text.
- Packages are keyed per clip; unchanged clips are never sent to the model again.
