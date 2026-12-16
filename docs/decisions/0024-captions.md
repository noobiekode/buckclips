# 0024. Burn word-by-word ASS captions with bundled Poppins fonts

- Status: accepted
- Date: 2026-11-23
- Related: 0004, 0005, 0012, 0019, 0022

## Context

Captions are what make a short watchable with the sound off. Edit plans already carry the clip's transcript words in source time (ADR 0023). We need captions that:

- look the same on every machine (Mac, Windows, Linux), including the paid desktop app;
- render Latin and Devanagari (Hindi/Hinglish streams, ADR 0012/0022) without tofu boxes;
- highlight the word being spoken, without flicker;
- stay clear of faces and of the platforms' own buttons and description text;
- can't be restyled by whatever text the transcript contains.

## Decision

- **Format:** one ASS file per clip (`clips/<id>/captions.ass`), burned in by libass (`subtitles` filter) after concatenation, so a caption page can flow across a segment join. `PlayResX/Y` equal the output size, so all sizes are output pixels.
- **Timing:** words are mapped from source time to output time per segment. Words are grouped into **pages** of at most `short_max_words`/`short_max_chars` (shorts) or `long_max_words`/`long_max_chars` (long clips), breaking at pauses (`pause_break_s`) and sentence ends (including `।`). Within a page there is **one event per word**, showing the whole page with that word highlighted; each event ends where the next word starts, so the highlight moves and the text never blinks. A finished page lingers up to 0.4 s, never into the next page.
- **Styles** (`captions.style`): `bold` (white, heavy outline, yellow active word, uppercase; default), `pop` (green active word that grows), `boxed` (text on a dark box), `clean` (sentence case, soft shadow, no highlight). A plan may name its own style (`captions.style` in the plan); `"default"` means the configured one.
- **Placement:** shorts are centred at `captions.short_position` (0.70 of the height): below where faces usually are, above TikTok/Reels/Shorts buttons and descriptions. Long clips use the bottom centre with a 7 % margin. *(Amended by ADR 0033: moved into the platform safe zone when it falls outside it.)*
- **Fonts:** Poppins ExtraBold and SemiBold (SIL OFL 1.1, Indian Type Foundry) ship in `buckclips/assets/fonts/` and are passed with `fontsdir`. One family covers Latin and Devanagari. OFL allows bundling in free and paid software.
- **Safety:** `{`, `}` and `\` in transcript text are replaced before writing ASS, so text can't inject override tags.
- **Missing libass:** clips still render, without captions, with a note pointing to `buckclips doctor` (ADR 0019). `captions.enabled = false` turns captions off.
- **Romanized Hinglish** (ADR 0022) is the next step; `build_ass` already accepts replacement words for it.

## Alternatives considered

- **ASS `\k` karaoke tags in one event per page:** fewer events, but libass's karaoke sweep looks dated, and per-word scale ("pop") isn't possible.
- **System fonts (Arial, Impact):** differ per OS and lack Devanagari; captions would look different in the desktop app on Windows.
- **Drawing captions with Pillow/OpenCV per frame:** violates ADR 0005 and is slow.
- **Separate caption pass after the render:** a second encode, losing quality and time.

## Consequences

- The render key includes the captions settings, so changing the style re-renders clips (without re-planning).
- Measuring text width uses character counts, not font metrics; very wide words can wrap to two lines, which libass handles (smart wrapping).
- Adding a style is a new entry in `buckclips.render.captions.STYLES` plus a docs line.
