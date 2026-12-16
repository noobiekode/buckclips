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

from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from buckclips.config import CaptionSettings
from buckclips.models import ClipFormat, EditPlan, TimeRange, Word

# Sentence-final punctuation, including the Devanagari danda.
_SENTENCE_END = (".", "?", "!", "।", "॥")
# Keep a finished page on screen briefly (reading time), but never into the next one.
_LINGER_S = 0.4


@dataclass(frozen=True)
class CaptionStyle:
    """A caption look. Sizes are fractions of the output height."""

    font: str  # family name inside the bundled font file
    size: float
    text: str  # RGB hex, e.g. "FFFFFF"
    highlight: str | None  # colour of the word being spoken; None = no highlight
    outline: float  # outline thickness as a fraction of the font size
    shadow: float
    box: bool  # opaque rounded-ish box behind the text instead of an outline
    uppercase: bool
    pop: bool  # enlarge the word being spoken


STYLES: dict[str, CaptionStyle] = {
    # White, heavy outline, yellow active word: the classic gaming-shorts look.
    "bold": CaptionStyle(
        "Poppins ExtraBold", 0.058, "FFFFFF", "FFD400", 0.09, 0.03, False, True, False
    ),
    # Like bold, but the active word is green and grows: more energetic.
    "pop": CaptionStyle(
        "Poppins ExtraBold", 0.058, "FFFFFF", "39FF14", 0.09, 0.03, False, True, True
    ),
    # Text on a dark box: readable over any background, calmer.
    "boxed": CaptionStyle(
        "Poppins ExtraBold", 0.052, "FFFFFF", "FFD400", 0.18, 0.0, True, False, False
    ),
    # Sentence case, soft shadow, no highlight: for talk and long clips.
    "clean": CaptionStyle(
        "Poppins SemiBold", 0.055, "FFFFFF", None, 0.05, 0.04, False, False, False
    ),
}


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


def _page_text(page: list[TimedWord], active: int | None, style: CaptionStyle) -> str:
    parts = []
    for i, w in enumerate(page):
        text = w.text.upper() if style.uppercase else w.text
        if i == active and style.highlight is not None:
            grow = r"\fscx112\fscy112" if style.pop else ""
            text = f"{{\\c{ass_colour(style.highlight)}{grow}}}{text}{{\\r}}"
        parts.append(text)
    return " ".join(parts)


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
    style = STYLES[name or settings.style]
    pages = paginate(
        timed,
        settings.short_max_words if short else settings.long_max_words,
        settings.short_max_chars if short else settings.long_max_chars,
        settings.pause_break_s,
    )

    size = round(style.size * height)
    outline = round(style.outline * size, 1)
    shadow = round(style.shadow * size, 1)
    margin_lr = round(width * 0.06)
    if short:
        # Middle-centre anchor at an explicit point: below the faces, above the
        # platform's buttons and description.
        y = position if position is not None else settings.short_position
        position_tag = f"{{\\an5\\pos({width // 2},{round(height * y)})}}"
        margin_v = 0
    else:
        position_tag = ""  # bottom-centre via the style's alignment and margin
        margin_v = round(height * 0.07)
    border_style = 3 if style.box else 1  # 3 = opaque box sized by Outline
    back = ass_colour("000000", 0x60 if style.box else 0x80)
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
        f"{ass_colour('000000')},{back},0,0,0,0,100,100,0,0,{border_style},{outline},"
        f"{shadow},2,{margin_lr},{margin_lr},{margin_v},1",
        # The hook: black text on a white box (BorderStyle 3 draws the box in the
        # outline colour), the common "title card" look at the top of shorts.
        f"Style: Hook,Poppins ExtraBold,{round(0.042 * height)},{ass_colour('111111')},"
        f"{ass_colour('111111')},{ass_colour('FFFFFF')},{ass_colour('000000', 0x80)},"
        f"0,0,0,0,100,100,0,0,3,{round(0.012 * height)},0,8,{round(width * 0.09)},"
        f"{round(width * 0.09)},0,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ])  # fmt: skip

    events: list[str] = []
    if hook:
        # Clear of the captions and the faces: near the top of the picture, or for a
        # stacked layout just below the seam captions, on the gameplay.
        cam = plan.layout.cam_share if plan.layout.kind == "stacked" else None
        hook_y = round(height * ((cam + 0.08) if cam is not None else 0.10))
        end = min(settings.hook_s, plan.duration)
        text = hook.replace("{", "(").replace("}", ")").replace("\\", "/")
        events.append(
            f"Dialogue: 1,{_ts(0)},{_ts(end)},Hook,,0,0,0,,"
            f"{{\\an8\\pos({width // 2},{hook_y})\\fad(120,300)}}{text}"
        )
    for p, page in enumerate(pages):
        next_start = pages[p + 1][0].start if p + 1 < len(pages) else None
        page_end = page[-1].end + _LINGER_S
        if next_start is not None:
            page_end = min(page_end, next_start)
        if style.highlight is None:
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
            events.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Main,,0,0,0,,{position_tag}{text}")
    return header + "\n" + "\n".join(events) + "\n"
