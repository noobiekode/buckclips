# 0033. Caption safe zones: keep text clear of TikTok, Shorts and Reels buttons

- Status: accepted
- Date: 2026-12-17
- Related: 0024 (amends its placement), 0032

## Context

Shorts captions were centred at a fixed 0.70 of the height with 6 % side margins, and the hook at 0.10 from the top. TikTok, YouTube Shorts and Instagram Reels cover parts of a short with their own buttons (down the right edge), the channel name and description (along the bottom) and a header (at the top). A long caption page could run under the like and share buttons, and a `short_position` set by hand could put captions under the description. Clips should look right on the phone the first time.

## Decision

- **A safe zone per platform:** `SAFE_ZONES` in `buckclips.render.captions` lists the covered top, bottom, left and right of a 9:16 frame as fractions. Shorts and Reels use the figures Google and Meta publish; TikTok publishes none, so its row is the figure third-party templates agree on (108 / 320 / 60 / 120 px of 1080×1920). `all` is the largest of each edge.
- **`captions.safe_zone`** chooses one: `all` (default), `tiktok`, `shorts`, `reels` or `none`. It's part of the `[captions]` section, so the render cache key already covers it: changing it re-renders clips.
- **Placement on shorts:**
  - The caption block's centre is clamped so a two-line block (1.2 em per line plus outline) fits between the covered top and bottom. A position already inside is kept. When the band is too small for the block, it's centred in the band.
  - The style's MarginL/MarginR are at least the covered sides (and never under 6 %). libass wraps lines inside them, and the text is centred between them, so it stays off the right-hand buttons and sits a little left of the frame's centre.
  - The hook is never above the covered top, and its margins follow the same rule (never under 9 %).
- **Long 16:9 clips** are unchanged. **Caption previews** use `none`, because a preview shows the style, not its position.

## Alternatives considered

- **Per-platform renders** (one file per app): exact, but triples render time and storage for a few percent of frame.
- **Only the tighter TikTok figures as the default:** captions would stay near 0.70, but would sit under the Shorts and Reels descriptions as Google and Meta draw them.
- **Measuring the rendered text** to place it exactly: needs font metrics in Python. The two-line estimate is conservative and libass already handles wrapping.

## Consequences

- With the default, shorts' captions move from about 0.70 to about 0.58 of the height and roughly 60 px left of centre on 1080×1920. In plain crop layouts that's closer to the middle of the action; users posting only to TikTok can pick `tiktok`.
- Google's and Meta's figures are drawn for ads, whose overlays are a little larger, so the zone errs on the safe side. The table is easy to update when an app changes its layout.
- Existing clips change only when re-rendered.
