"""Word-by-word captions as an ASS subtitle file, burned in by libass (ADR 0024).

Words are grouped into short "pages" (a few words that appear together). Within a
page, one ASS event per word shows the whole page with *that* word highlighted, and
each word's event lasts until the next word starts, so the highlight moves without
the text ever blinking off. Times come from the plan's words (source seconds) and
are mapped onto the output timeline segment by segment, so trimmed or reordered
plans keep their captions in sync.

``PlayResX/Y`` equal the output size, so every size and position below is in output
pixels. Fonts ship with buckclips (Poppins, OFL: Latin and Devanagari) and are passed
to libass with ``fontsdir``, so captions look the same on every machine.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from buckclips.config import CaptionSettings
from buckclips.models import CaptionLook, ClipFormat, EditPlan, TimeRange, Word

# Sentence-final punctuation, including the Devanagari danda.
_SENTENCE_END = (".", "?", "!", "।", "॥")
# Keep a finished page on screen briefly (reading time), but never into the next one.
_LINGER_S = 0.4


@dataclass(frozen=True, kw_only=True)
class CaptionStyle:
    """A caption look. Sizes are fractions of the output height; colours are RGB hex."""

    name: str  # shown in the app
    hint: str  # one line under the preview
    font: str  # family name inside the bundled font file
    size: float
    text: str = "FFFFFF"
    highlight: str | None = None  # text colour of the word being spoken; None = no highlight
    outline: float = 0.0  # outline thickness (box padding when boxed), fraction of font size
    outline_colour: str = "000000"
    highlight_outline: str | None = None  # outline colour of the active word (neon)
    shadow: float = 0.0
    glow: float = 0.0  # blur of the outline, in pixels per 1000 px of height
    box: bool = False  # a dark box behind the whole page instead of an outline
    box_alpha: int = 0x60  # 0 = opaque, 255 = invisible
    word_box: str | None = None  # a box of this colour behind the active word only
    word_box_pad: float = 0.14  # its padding, fraction of the font size
    uppercase: bool = False
    pop: bool = False  # enlarge the word being spoken
    spacing: float = 0.0  # extra letter spacing, fraction of the font size


# Keep in step with CaptionStyleName in buckclips.config and CAPTION_STYLES in web/lib/api.ts.
STYLES: dict[str, CaptionStyle] = {
    # White, heavy outline, yellow active word: the classic gaming-shorts look.
    "bold": CaptionStyle(
        name="Bold", hint="Big white words, yellow active word",
        font="Poppins ExtraBold", size=0.058, highlight="FFD400", outline=0.09,
        shadow=0.03, uppercase=True,
    ),
    # Like bold, but the active word is green and grows: more energetic.
    "pop": CaptionStyle(
        name="Pop", hint="The active word grows, high energy",
        font="Poppins ExtraBold", size=0.058, highlight="39FF14", outline=0.09,
        shadow=0.03, uppercase=True, pop=True,
    ),
    # Text on a dark box: readable over any background, calmer.
    "boxed": CaptionStyle(
        name="Boxed", hint="Words on a dark box, easy to read",
        font="Poppins ExtraBold", size=0.052, highlight="FFD400", outline=0.18, box=True,
    ),
    # Sentence case, soft shadow, no highlight: for talk and long clips.
    "clean": CaptionStyle(
        name="Clean", hint="Subtle, sentence case, no highlight",
        font="Poppins SemiBold", size=0.055, outline=0.05, shadow=0.04,
    ),
    # Uppercase white words; the one being said sits on a bright green box.
    "punch": CaptionStyle(
        name="Punch", hint="Active word on a green box",
        font="Poppins ExtraBold", size=0.056, outline=0.07, shadow=0.03,
        highlight="FFFFFF", word_box="22C55E", uppercase=True,
    ),
    # Huge yellow words with a thick outline; the active word turns red.
    "loud": CaptionStyle(
        name="Loud", hint="Huge yellow words, red active word",
        font="Poppins ExtraBold", size=0.068, text="FFE600", highlight="FF2D2D",
        outline=0.13, shadow=0.04, uppercase=True,
    ),
    # Small sentence-case text on a soft dark box, nothing moving.
    "minimal": CaptionStyle(
        name="Minimal", hint="Small text on a soft box",
        font="Poppins SemiBold", size=0.040, outline=0.22, box=True, box_alpha=0x70,
    ),
    # Sentence case with a thin outline and a pink-red active word.
    "social": CaptionStyle(
        name="Social", hint="Sentence case, red active word",
        font="Poppins ExtraBold", size=0.050, highlight="FE2C55", outline=0.06, shadow=0.03,
    ),
    # Glowing cyan words; the active word glows magenta.
    "neon": CaptionStyle(
        name="Neon", hint="Glowing cyan, magenta active word",
        font="Poppins ExtraBold", size=0.056, text="7DF9FF", highlight="FF4DF5",
        outline=0.05, outline_colour="00B7FF", highlight_outline="D600FF", glow=5.0,
        uppercase=True, spacing=0.04,
    ),
    # Calm sentence case with a warm active word: interviews and talk.
    "podcast": CaptionStyle(
        name="Podcast", hint="Calm sentence case, warm highlight",
        font="Poppins SemiBold", size=0.048, highlight="FFC24A", outline=0.04, shadow=0.05,
    ),
    # Uppercase words on a dark box; the active word gets a green marker.
    "highlighter": CaptionStyle(
        name="Highlighter", hint="Dark box, green marker on the active word",
        font="Poppins ExtraBold", size=0.050, outline=0.16, box=True, box_alpha=0x18,
        word_box="2BE36B", uppercase=True,
    ),
}  # fmt: skip


def apply_look(style: CaptionStyle, look: CaptionLook | None) -> CaptionStyle:
    """``style`` with a plan's own font, colours and size on top."""
    if look is None:
        return style
    changes: dict[str, object] = {}
    if look.font:
        changes["font"] = look.font
    if look.text:
        changes["text"] = look.text.upper()
    if look.outline:
        changes["outline_colour"] = look.outline.upper()
    if look.accent:
        # Styles that box the active word take the colour for the box; the rest for
        # the word itself (which turns a style without a highlight into one with it).
        changes["word_box" if style.word_box is not None else "highlight"] = look.accent.upper()
    if look.size is not None:
        changes["size"] = round(style.size * look.size, 4)
    if look.uppercase is not None:
        changes["uppercase"] = look.uppercase
    return dataclasses.replace(style, **changes)  # type: ignore[arg-type]


def fonts_dir() -> Path:
    """Directory of the bundled caption fonts."""
    return Path(str(resources.files("buckclips").joinpath("assets/fonts")))


@dataclass(frozen=True)
class TimedWord:
    start: float  # output seconds
    end: float
    text: str


def clean_text(text: str) -> str:
    # Braces start ASS override blocks and backslashes start escapes; transcript text
    # must never be able to restyle or move captions.
    return text.strip().replace("{", "(").replace("}", ")").replace("\\", "/")


def output_words(words: list[Word], segments: list[TimeRange]) -> list[TimedWord]:
    """Map source-time words onto the output timeline, segment by segment."""
    out: list[TimedWord] = []
    offset = 0.0
    for seg in segments:
        for w in words:
            if w.end <= seg.start or w.start >= seg.end:
                continue
            text = clean_text(w.text)
            start = max(w.start, seg.start) - seg.start + offset
            end = min(w.end, seg.end) - seg.start + offset
            if text and end > start:
                out.append(TimedWord(start, end, text))
        offset += seg.duration
    return out


def paginate(
    words: list[TimedWord], max_words: int, max_chars: int, pause_s: float
) -> list[list[TimedWord]]:
    """Group words into pages that are short, and break at pauses and sentence ends."""
    pages: list[list[TimedWord]] = []
    current: list[TimedWord] = []
    for w in words:
        if current:
            chars = sum(len(x.text) + 1 for x in current) + len(w.text)
            if (
                len(current) >= max_words
                or chars > max_chars
                or w.start - current[-1].end > pause_s
                or current[-1].text.endswith(_SENTENCE_END)
            ):
                pages.append(current)
                current = []
        current.append(w)
    if current:
        pages.append(current)
    return pages


def _ts(t: float) -> str:
    cs = max(0, round(t * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_colour(rgb: str, alpha: int = 0) -> str:
    # ASS colours are &HAABBGGRR (alpha 00 = opaque).
    r, g, b = rgb[0:2], rgb[2:4], rgb[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _gap(style: CaptionStyle) -> str:
    # A word box needs room: a normal space plus a hard space (\\h) keeps it off the
    # neighbouring words. Both layers must use the same gap so the box lines up.
    return " \\h" if style.word_box is not None else " "


def _page_text(page: list[TimedWord], active: int | None, style: CaptionStyle) -> str:
    parts = []
    for i, w in enumerate(page):
        text = w.text.upper() if style.uppercase else w.text
        if i == active and style.highlight is not None:
            grow = r"\fscx112\fscy112" if style.pop else ""
            edge = f"\\3c{ass_colour(style.highlight_outline)}" if style.highlight_outline else ""
            text = f"{{\\c{ass_colour(style.highlight)}{edge}{grow}}}{text}{{\\r}}"
        parts.append(text)
    return _gap(style).join(parts)


def _word_box_text(page: list[TimedWord], active: int, style: CaptionStyle) -> str:
    """The page again, every word invisible except the active one, which sits on a box.

    Drawn on a layer above the page with the same font, size and position, so the
    box lands exactly behind the active word (libass boxes each run of text, and
    the hidden words keep the line's layout).
    """
    assert style.word_box is not None
    hidden = r"{\1a&HFF&\3a&HFF&\4a&HFF&}"
    parts = []
    for i, w in enumerate(page):
        text = w.text.upper() if style.uppercase else w.text
        if i == active:
            colour = ass_colour(style.highlight or "0B0B0B")
            text = (
                f"{{\\1a&H00&\\3a&H00&\\c{colour}\\3c{ass_colour(style.word_box)}}}{text}{hidden}"
            )
        parts.append(text)
    return hidden + _gap(style).join(parts)


@dataclass(frozen=True)
class SafeZone:
    """How much of each edge of a 9:16 frame an app covers, as fractions of the frame.

    Text inside these margins can end up under the app's like and share buttons, the
    channel name or the description.
    """

    top: float
    bottom: float
    left: float
    right: float


#: Covered edges per platform, on a 1080x1920 frame (ADR 0033). Shorts and Reels are
#: the figures Google and Meta publish (they're drawn for ads, whose buttons are a
#: little larger, so they're on the safe side); TikTok publishes none, so its row is
#: the figure third-party templates agree on.
SAFE_ZONES: dict[str, SafeZone] = {
    "tiktok": SafeZone(top=108 / 1920, bottom=320 / 1920, left=60 / 1080, right=120 / 1080),
    "shorts": SafeZone(top=288 / 1920, bottom=672 / 1920, left=48 / 1080, right=192 / 1080),
    "reels": SafeZone(top=0.14, bottom=0.35, left=0.06, right=0.06),
    "none": SafeZone(top=0.0, bottom=0.0, left=0.0, right=0.0),
}
SAFE_ZONES["all"] = SafeZone(
    top=max(z.top for z in SAFE_ZONES.values()),
    bottom=max(z.bottom for z in SAFE_ZONES.values()),
    left=max(z.left for z in SAFE_ZONES.values()),
    right=max(z.right for z in SAFE_ZONES.values()),
)


def _safe_centre(y: float, half: float, low: float, high: float) -> float:
    """``y`` moved so a block ``half`` tall either side of it stays in [low, high].

    When the block can't fit at all, it is centred in the band: half over each edge
    is better than all of it over one.
    """
    if high - low < 2 * half:
        return (low + high) / 2
    return min(max(y, low + half), high - half)


def build_ass(
    plan: EditPlan,
    width: int,
    height: int,
    settings: CaptionSettings,
    words: list[Word] | None = None,
    position: float | None = None,
) -> str | None:
    """The ASS file for a plan, or None when it has no words to show.

    Args:
        plan: The clip's edit plan (its ``captions`` words are used).
        width: Output width in pixels.
        height: Output height in pixels.
        settings: Caption settings (style, page limits, position).
        words: Words to use instead of ``plan.captions.words`` (e.g. romanized).
        position: Vertical centre for shorts (fraction of height), overriding
            ``settings.short_position``; the stacked layout puts captions on the seam.
    """
    short = plan.format is ClipFormat.SHORT_9X16
    hook = plan.hook.strip() if plan.hook and short and settings.hook_s > 0 else None
    if words is None:
        words = plan.captions.shown_words() if plan.captions is not None else []
    timed = output_words(words, plan.segments)
    if not timed and not hook:
        return None
    name = plan.captions.style if plan.captions and plan.captions.style in STYLES else None
    look = plan.captions.look if plan.captions else None
    style = apply_look(STYLES[name or settings.style], look)
    pages = paginate(
        timed,
        settings.short_max_words if short else settings.long_max_words,
        settings.short_max_chars if short else settings.long_max_chars,
        settings.pause_break_s,
    )

    size = round(style.size * height)
    outline = round(style.outline * size, 1)
    shadow = round(style.shadow * size, 1)
    zone = SAFE_ZONES[settings.safe_zone] if short else SAFE_ZONES["none"]
    # Never closer than 6 % to a side; more where the app has buttons (the right
    # edge on every platform). The margins also set where libass wraps a line.
    margin_l = round(width * max(0.06, zone.left))
    margin_r = round(width * max(0.06, zone.right))
    if short:
        # Middle-centre anchor at an explicit point: below the faces, inside the
        # safe zone. Centred between the margins rather than on the frame, so text
        # that fills the width still stays clear of the right-hand buttons.
        y = position if position is not None else settings.short_position
        # Half the block's height, assuming a page can wrap onto two lines (line
        # height ~1.2 em) plus its outline or box padding.
        half = (size * 1.2 + outline) / height
        y = _safe_centre(y, half, zone.top, 1 - zone.bottom)
        x = (margin_l + width - margin_r) // 2
        position_tag = f"{{\\an5\\pos({x},{round(height * y)})}}"
        margin_v = 0
    else:
        position_tag = ""  # bottom-centre via the style's alignment and margin
        margin_v = round(height * 0.07)
    border_style = 3 if style.box else 1  # 3 = opaque box sized by Outline
    back = ass_colour("000000", style.box_alpha if style.box else 0x80)
    spacing = round(style.spacing * size, 1)
    word_box_style = ""
    if style.word_box is not None:
        pad = round(style.word_box_pad * size, 1)
        word_box_style = (
            f"\nStyle: WordBox,{style.font},{size},{ass_colour(style.text)},"
            f"{ass_colour(style.text)},{ass_colour(style.word_box)},{ass_colour('000000', 0xFF)},"
            f"0,0,0,0,100,100,{spacing},0,3,{pad},0,2,{margin_l},{margin_r},{margin_v},1"
        )
    hook_l = round(width * max(0.09, zone.left))
    hook_r = round(width * max(0.09, zone.right))
    glow = f"{{\\blur{round(style.glow * height / 1000, 1)}}}" if style.glow else ""
    header = "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # Bold=0: the weight comes from the font file; faux bold would smear it.
        f"Style: Main,{style.font},{size},{ass_colour(style.text)},{ass_colour(style.text)},"
        f"{ass_colour(style.outline_colour)},{back},0,0,0,0,100,100,{spacing},0,{border_style},"
        f"{outline},{shadow},2,{margin_l},{margin_r},{margin_v},1{word_box_style}",
        # The hook: black text on a white box (BorderStyle 3 draws the box in the
        # outline colour), the common "title card" look at the top of shorts.
        f"Style: Hook,Poppins ExtraBold,{round(0.042 * height)},{ass_colour('111111')},"
        f"{ass_colour('111111')},{ass_colour('FFFFFF')},{ass_colour('000000', 0x80)},"
        f"0,0,0,0,100,100,0,0,3,{round(0.012 * height)},0,8,{hook_l},{hook_r},0,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ])  # fmt: skip

    events: list[str] = []
    if hook:
        # Clear of the captions and the faces: near the top of the picture, or for a
        # stacked layout just below the seam captions, on the gameplay.
        lay = plan.layout
        cam = lay.cam_share if lay.kind == "stacked" and lay.cam_position == "top" else None
        # Never above the safe zone, where the app draws its own header.
        hook_top = max((cam + 0.08) if cam is not None else 0.10, zone.top)
        hook_y = round(height * hook_top)
        hook_x = (hook_l + width - hook_r) // 2
        end = min(settings.hook_s, plan.duration)
        text = hook.replace("{", "(").replace("}", ")").replace("\\", "/")
        events.append(
            f"Dialogue: 1,{_ts(0)},{_ts(end)},Hook,,0,0,0,,"
            f"{{\\an8\\pos({hook_x},{hook_y})\\fad(120,300)}}{text}"
        )
    for p, page in enumerate(pages):
        next_start = pages[p + 1][0].start if p + 1 < len(pages) else None
        page_end = page[-1].end + _LINGER_S
        if next_start is not None:
            page_end = min(page_end, next_start)
        if style.highlight is None and style.word_box is None:
            spans: list[tuple[float, float, int | None]] = [(page[0].start, page_end, None)]
        else:
            spans = [
                (w.start if i else page[0].start,
                 page[i + 1].start if i + 1 < len(page) else page_end, i)
                for i, w in enumerate(page)
            ]  # fmt: skip
        for start, end, active in spans:
            if end - start < 0.01:
                continue
            text = _page_text(page, active, style)
            events.append(
                f"Dialogue: 0,{_ts(start)},{_ts(end)},Main,,0,0,0,,{position_tag}{glow}{text}"
            )
            if style.word_box is not None and active is not None:
                boxed = _word_box_text(page, active, style)
                events.append(
                    f"Dialogue: 2,{_ts(start)},{_ts(end)},WordBox,,0,0,0,,{position_tag}{boxed}"
                )
    return header + "\n" + "\n".join(events) + "\n"
