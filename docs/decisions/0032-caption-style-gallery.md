# 0032. Caption style gallery: more looks, a per-word box layer, real previews

- Status: accepted
- Date: 2026-12-17
- Related: 0024 (amends its list of styles)

## Context

Creators pick clippers partly by how the captions look. Other clippers offer a gallery of named caption looks with a preview each (a coloured box behind the spoken word, a marker highlight, neon glow, huge yellow text). buckclips had four styles and CSS imitations of them in the app, which never quite matched the burned-in result.

## Decision

- **Seven more styles** next to `bold`, `pop`, `boxed` and `clean`: `punch` (green box behind the active word), `loud` (huge yellow, red active word), `neon` (glow), `highlighter` (dark page box, green marker on the active word), `social`, `podcast`, `minimal`. Names describe the look; they don't name people or platforms.
- **One list.** `buckclips.render.captions.STYLES` holds every style with its name and one-line hint; `buckclips.config.CaptionStyleName` and `CAPTION_STYLES` in `web/lib/api.ts` list the same ids, and a test checks all three plus the preview files.
- **Per-word box:** libass draws a `BorderStyle 3` box around each run of text, and `\1a`/`\3a` hide a run. So a second event on a higher layer repeats the page with every word invisible except the active one, which gets the box colour. Same font, size, gap and position mean the box lands exactly behind the word, while the page below keeps its own outline or box. A hard space (`\h`) next to each word keeps the box off its neighbours.
- **Glow** is a blurred coloured outline (`\blur`), scaled with the output height.
- **Previews are real frames:** `scripts/caption_previews.py` builds each style's ASS with `build_ass` and renders one frame with libass over a fixed gradient, cropped to the 3:4 card, into `web/public/captions/<id>.webp` (about 4 KB each). The app shows these instead of CSS imitations.

## Alternatives considered

- **Measure word widths and draw boxes with `drawbox`/ASS drawings:** needs font metrics in Python and breaks on wrapping; libass already knows where each word is.
- **CSS previews:** no build step, but they drift from what FFmpeg burns in (font, outline, box padding).
- **Emoji Drop and Behind Head now:** libass can't draw colour emoji (it would need image overlays per phrase), and drawing text behind a person needs segmentation. Both stay ideas.

## Consequences

- Plans and settings that use the old four names keep working.
- Changing a style means re-running the preview script (it needs an FFmpeg with libass, e.g. the Docker image).
- Word-box styles add one event per word, so their ASS files are about twice as long; libass handles it easily.
