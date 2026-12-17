"""Thumbnails: the sharpest frame near a clip's peak, in the clip's own layout (ADR 0026).

The frame is rendered through the same filtergraph as the clip (same crop, facecam
stack, size), minus captions, so the thumbnail always matches the video. The title
is drawn with libass in the caption font: big, outlined, in the lower-middle where
platforms don't put their own buttons.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path

import numpy as np

from buckclips.config import Settings
from buckclips.layout.facecam import read_frames
from buckclips.media import FFmpegTools, find_tools, run_ffmpeg
from buckclips.models import ClipFormat, EditPlan, MediaFiles, RangeFile, TimeRange
from buckclips.models.edit_plan import UNTRACKED
from buckclips.pipeline import Workspace
from buckclips.pipeline.io import write_text_atomic
from buckclips.render.captions import ass_colour, clean_text, fonts_dir
from buckclips.render.graph import (
    crop_size,
    filter_graph,
    input_args,
    output_spec,
    sendcmd_script,
)
from buckclips.render.stage import source_facts

_SEARCH_S = 1.5  # look this far either side of the peak for a sharp frame
_CANDIDATES = 7


def sharpest_time(
    tools: FFmpegTools, ws: Workspace, media: MediaFiles, peak: float, span: TimeRange
) -> float:
    """The source time near ``peak`` (inside ``span``) with the sharpest proxy frame.

    Peaks are often mid-action, so the exact peak frame can be motion-blurred; the
    variance of the Laplacian is a standard, cheap focus measure.
    """
    import cv2

    info = media.proxy_media
    if media.proxy is None or info is None or info.video is None:
        return peak
    lo, hi = max(span.start, peak - _SEARCH_S), min(span.end - 0.1, peak + _SEARCH_S)
    if hi <= lo:
        return min(max(peak, span.start), span.end - 0.1)
    times = list(np.linspace(lo, hi, _CANDIDATES))
    frames = read_frames(tools, ws.path(media.proxy), times, info.video.width, info.video.height)
    if not frames:
        return peak
    scores = [(float(cv2.Laplacian(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()), t)
              for t, f in frames if float(f.mean()) > 12.0]  # fmt: skip
    return max(scores)[1] if scores else peak


def strip_emoji(text: str) -> str:
    """Remove emoji and pictographs (libass can't draw colour emoji: they'd be boxes).

    The emoji stays in the post's title; only the thumbnail drops it.
    """
    kept = [c for c in text if not (unicodedata.category(c) == "So" or ord(c) > 0xFFFF
                                    or 0xFE00 <= ord(c) <= 0xFE0F or c == "\u200d")]  # fmt: skip
    return " ".join("".join(kept).split())


def title_ass(title: str, width: int, height: int, short: bool) -> str:
    """One full-frame ASS event drawing ``title`` (sanitised) in the caption font."""
    size = round(height * (0.042 if short else 0.085))
    outline = round(size * 0.1, 1)
    y = round(height * (0.62 if short else 0.80))
    text = clean_text(strip_emoji(title))
    return "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: T,Poppins ExtraBold,{size},{ass_colour('FFD400')},{ass_colour('FFD400')},"
        f"{ass_colour('000000')},{ass_colour('000000', 0x80)},0,0,0,0,100,100,0,0,1,"
        f"{outline},{round(size * 0.04, 1)},5,{round(width * 0.07)},{round(width * 0.07)},0,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        f"Dialogue: 0,0:00:00.00,0:00:10.00,T,,0,0,0,,{{\\pos({width // 2},{y})}}{text}",
    ]) + "\n"  # fmt: skip


def render_thumbnail(
    ws: Workspace,
    settings: Settings,
    plan: EditPlan,
    rng: RangeFile,
    at: float,
    out_path: Path,
    title: str | None,
) -> Path:
    """Render one frame of ``plan`` at source time ``at`` to a JPEG.

    Raises:
        MediaToolError: FFmpeg failed.
    """
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    src = source_facts(tools, ws, rng)
    out = output_spec(plan.format, src, settings.render.max_height, settings.render.max_fps)
    seg = TimeRange(start=at, end=at + 0.2)
    single = plan.model_copy(update={"segments": [seg], "captions": None})
    left = 0.0
    if plan.layout.kind not in UNTRACKED:
        cw, _ = crop_size(plan.format, src, plan.layout)
        left, _ = sendcmd_script(plan.layout.crop_track, seg, "crop@c0", src.width, cw)
    ass = None
    if title and tools.has_libass:
        ass = out_path.with_suffix(".ass")
        write_text_atomic(ass, title_ass(title, out.width, out.height,
                                         plan.format is ClipFormat.SHORT_9X16))  # fmt: skip
    graph = filter_graph(single, src, out, [None], [left], "anull", audio=False,
                         captions=ass, fonts=fonts_dir() if ass else None)  # fmt: skip
    out_path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(tools, [*input_args(single, src), "-filter_complex", graph, "-map", "[vout]",
                       "-frames:v", "1", "-q:v", "3", str(out_path)])  # fmt: skip
    if ass is not None:
        ass.unlink(missing_ok=True)
    return out_path
