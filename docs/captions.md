# Captions

Every rendered clip gets word-by-word captions burned in: the words being said appear a few at a time, and the word being spoken is highlighted. Captions need an FFmpeg with libass (`buckclips doctor` checks it; on macOS install `ffmpeg-full`). Design: [ADR 0024](decisions/0024-captions.md).

## Styles

Set `captions.style` in `buckclips.toml` (or `BUCKCLIPS_CAPTIONS__STYLE=pop`):

| Style | Look | Good for |
|---|---|---|
| `bold` (default) | White uppercase, heavy black outline, yellow active word | Gaming shorts |
| `pop` | Like bold; the active word turns green and grows | High-energy moments |
| `boxed` | White text on a dark box, yellow active word | Busy or bright footage |
| `clean` | Sentence case, soft shadow, no highlight | Talking, long 16:9 clips |

One clip can use a different style: edit its plan (`plans/<id>.json`), set `"captions": {"style": "pop", …}`, and run `buckclips render <project>`.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `captions.enabled` | `true` | Burn captions in at all |
| `captions.short_max_words` / `short_max_chars` | 3 / 14 | Most words / characters on screen at once in shorts |
| `captions.long_max_words` / `long_max_chars` | 7 / 36 | The same for long clips |
| `captions.pause_break_s` | 0.6 | A pause this long starts a new caption page |
| `captions.short_position` | 0.70 | Vertical centre of captions on shorts (0 = top, 1 = bottom) |

## Editing the words

Caption words live in each plan under `captions.words`, with times in **source** seconds. Fix a misheard word by editing its `text`, then `buckclips render <project>`. Only that clip is re-rendered.

## Fonts

Captions use Poppins (ExtraBold, SemiBold), bundled with buckclips under the SIL Open Font License. It covers Latin and Devanagari, so Hindi/Hinglish streams caption correctly. Characters outside it fall back to your system fonts.
