# Captions

Every rendered clip gets word-by-word captions burned in: the words being said appear a few at a time, and the word being spoken is highlighted. Captions need an FFmpeg with libass (`buckclips doctor` checks it; on macOS install `ffmpeg-full`). Design: [ADR 0024](decisions/0024-captions.md).

## Styles

Pick a style in the web app (Create → Captions, or a clip's Style tab: a gallery of previews), or set `captions.style` in `buckclips.toml` (or `BUCKCLIPS_CAPTIONS__STYLE=punch`):

| Style | Look | Good for |
|---|---|---|
| `bold` (default) | White uppercase, heavy black outline, yellow active word | Gaming shorts |
| `pop` | Like bold; the active word turns green and grows | High-energy moments |
| `punch` | White uppercase; the active word sits on a green box | Punchy, fast talk |
| `loud` | Huge yellow uppercase, thick outline, red active word | Hype moments, reactions |
| `neon` | Glowing cyan uppercase, magenta active word | Night, sci-fi, synthwave games |
| `highlighter` | Uppercase on a dark box, a green marker on the active word | Busy footage, max readability |
| `boxed` | White text on a dark box, yellow active word | Busy or bright footage |
| `social` | Sentence case, thin outline, pink-red active word | A familiar short-video look |
| `podcast` | Calm sentence case, warm active word | Just chatting, interviews |
| `minimal` | Small sentence case on a soft box, no highlight | Long clips, subtle captions |
| `clean` | Sentence case, soft shadow, no highlight | Talking, long 16:9 clips |

One clip can use a different style: pick it in the clip's Style tab, or edit its plan (`plans/<id>.json`), set `"captions": {"style": "neon", …}`, and run `buckclips render <project>`. From an AI agent, the MCP tools `make_clips` and `edit_clip` take `caption_style`, and `list_caption_styles` lists them.

The previews in the app are real frames from the caption renderer. After changing a style in `core/buckclips/render/captions.py`, render them again with `uv run python scripts/caption_previews.py` (needs FFmpeg with libass; `--ffmpeg PATH` to pick one).

## Your own font, colours and size

On top of any style, a clip can have its own **font**, **colours** (the words, the active word, the outline), **size** (60–160 % of the style's) and **capitals** (all caps or as spoken). In the app: open a clip's editor, **Style** tab, below the styles. Tick **Use these captions on every clip of this project** to give every clip the same style and look, then **Save & re-render**.

The bundled fonts (Poppins ExtraBold and SemiBold) work everywhere. In a plan file, `captions.look.font` can name any font installed on the computer that renders.

```json
"captions": {
  "style": "bold",
  "look": { "font": "Poppins SemiBold", "accent": "FF2D2D", "size": 1.3 },
  "words": [ ... ]
}
```

Colours are RGB hex without `#`. In styles that put a box behind the active word (`punch`, `highlighter`), `accent` colours the box. Leave a field out to keep the style's own. Through the API: `PUT /api/v1/projects/{id}/plans/{clip}` with `caption_look` for one clip, or `PUT /api/v1/projects/{id}/captions` with `caption_style` and `caption_look` for all of them (`{}` clears the look).

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `captions.enabled` | `true` | Burn captions in at all |
| `captions.script` | `auto` | `auto`, `roman` or `native`; see below |
| `captions.short_max_words` / `short_max_chars` | 3 / 14 | Most words / characters on screen at once in shorts |
| `captions.long_max_words` / `long_max_chars` | 7 / 36 | The same for long clips |
| `captions.pause_break_s` | 0.6 | A pause this long starts a new caption page |
| `captions.short_position` | 0.70 | Vertical centre of captions on shorts (0 = top, 1 = bottom); moved into the safe zone when outside it |
| `captions.safe_zone` | `all` | Keep shorts' captions and hook clear of an app's buttons and text: `all`, `tiktok`, `shorts`, `reels` or `none` (see below) |

## Safe zones

TikTok, YouTube Shorts and Instagram Reels draw their own buttons, channel name and description over a short. Text under them can't be read. `captions.safe_zone` keeps the captions and the hook line out of those parts ([ADR 0033](decisions/0033-caption-safe-zones.md)):

| Value | Covered top / bottom / left / right (of a 1080×1920 frame) | Source |
|---|---|---|
| `all` (default) | 15 % / 35 % / 6 % / 18 % | The largest of the three below |
| `tiktok` | 108 / 320 / 60 / 120 px | Third-party templates (TikTok publishes none) |
| `shorts` | 288 / 672 / 48 / 192 px | Google's Shorts safe zone |
| `reels` | 14 % / 35 % / 6 % / 6 % | Meta's Reels guidance |
| `none` | nothing | Captions where `short_position` says, centred |

What it changes, on shorts only:

- **Height:** a caption block (up to two lines) is moved up or down until it fits between the covered top and bottom. With `all`, the default `short_position` of 0.70 lands at about 0.58. A position already inside the zone isn't touched.
- **Sides:** lines wrap before the right-hand buttons, and the text is centred between the margins, so it sits slightly left of the frame's centre.
- **Hook:** never above the covered top.

Google's and Meta's figures are drawn for ads, whose buttons are a little larger, so they err on the safe side. If you only post to TikTok, `safe_zone = "tiktok"` keeps captions lower (0.70 fits there). Long 16:9 clips are not affected.

**In the app:**

- **Settings → Captions on shorts** sets the default. Each choice shows a tiny phone with the covered edges shaded. New clips use it; re-render older ones to apply it.
- **Create → Captions → Keep clear of** picks it for one run.
- In the **clip editor**, **Show app buttons** (All, TikTok, Shorts, Reels) shades what that app covers on top of the clip, with mock buttons and description, so you can see why the captions sit where they do. The ✓ marks the app your setting keeps clear of.

From the command line, `buckclips run --safe-zone tiktok <link>` sets it for one run. The API's `POST /runs`, Autopilot watches and the MCP tool `make_clips` take `safe_zone` too.

## Hindi and Hinglish (script)

Hindi streams are transcribed in Devanagari, but most viewers of Indian gaming content read romanized Hinglish ("bhai ye kya ho gaya"). `captions.script` decides ([ADR 0022](decisions/0022-caption-script-and-transliteration.md)):

| Value | Captions |
|---|---|
| `auto` (default) | Romanized when at least 30 % of the transcript's letters are Indic script; otherwise as transcribed |
| `roman` | Romanized whenever there is any Indic text |
| `native` | Exactly as transcribed (Devanagari stays Devanagari) |

Romanizing happens once per clip, in the `plan` stage:

- **With a key for the `package` model** (cheap, Haiku class), the model romanizes the clip's words one for one. It writes English words spelled in Devanagari as English ("सब्सक्राइब" → "subscribe"). Costs a fraction of a cent per clip and counts towards the run's cost cap.
- **Without a key, or when the budget runs out,** built-in rules write everyday Hinglish ("bhai", "kya", "nahin", "kamra"). English loanwords come out phonetically ("sabskraib"), and the run says so.

The result is stored in the plan as `captions.display` (one entry per word, with `display_source`: `llm`, `rules` or `manual`). Timings never change, so the highlight stays in sync. To fix a word, edit its entry in `display` and run `buckclips render <project>`.

## Editing the words

Caption words live in each plan under `captions.words`, with times in **source** seconds. Fix a misheard word by editing its `text` (or its `display` entry, when the plan has one), then `buckclips render <project>`. Only that clip is re-rendered.

## Fonts

Captions use Poppins (ExtraBold, SemiBold), bundled with buckclips under the SIL Open Font License. It covers Latin and Devanagari, so Hindi/Hinglish streams caption correctly. Characters outside it fall back to your system fonts.

## Hook titles (shorts)

When the AI ranks clips, it writes a **hook** for each one: a line of at most 8 words, in the stream's language, meant to make viewers stay ("He did NOT see that coming"). Shorts show it at the top as a white title card for their first 3 seconds, fading out.

- Change the length with `captions.hook_s` (seconds), or turn it off with `hook_s = 0`.
- Each clip's hook is the `hook` field of `plans/<id>.json`. Edit it in the web app's clip editor (Text tab) or in the file, then re-render.
- With a stacked layout, the hook sits just below the seam captions, so it covers neither the face nor the captions. Otherwise it's near the top of the picture.
- Without an AI key there's no hook unless you write one yourself.
- Like captions, the hook needs FFmpeg with libass.
