"""Free tools on top of the pipeline (roadmap): subtitles and captioning a whole video.

- :func:`subtitles` writes SRT or WebVTT for a project's transcript, or for one clip
  in that clip's own time.
- :func:`caption_whole_video` captions a whole (short) video without picking moments:
  it transcribes, then renders the full length as one clip, as a 9:16 short (reframed,
  facecam layouts, safe zones) or a 16:9 cut, with the usual captions, title and
  thumbnail. It reuses the normal stages by writing a ``selection.json`` that holds
  the whole video as the one chosen clip.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from buckclips.config import Settings
from buckclips.models import ClipFormat, EditPlan, Transcript, Word
from buckclips.models.candidates import Candidate, ClipKind, Selection, WhyRecord
from buckclips.models.source import SourceInfo
from buckclips.pipeline import Stage, Workspace, read_model, write_model
from buckclips.pipeline.events import ProgressCallback, ignore_progress
from buckclips.render.captions import TimedWord, clean_text, output_words, paginate

SubtitleFormat = Literal["srt", "vtt"]
Shape = Literal["short", "long"]

# Subtitle lines: up to ~42 characters (the usual broadcast limit) and 8 words, a new
# cue after a pause, so they read well under any video.
_SUB_WORDS = 8
_SUB_CHARS = 42
_SUB_PAUSE_S = 0.7


def _stamp(seconds: float, sep: str) -> str:
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def format_cues(words: list[TimedWord], fmt: SubtitleFormat) -> str:
    """SRT or WebVTT text for timed words, grouped into readable cues."""
    sep = "," if fmt == "srt" else "."
    pages = paginate(words, _SUB_WORDS, _SUB_CHARS, _SUB_PAUSE_S)
    out: list[str] = ["WEBVTT", ""] if fmt == "vtt" else []
    for i, page in enumerate(pages, start=1):
        text = " ".join(w.text for w in page).strip()
        if not text:
            continue
        if fmt == "srt":
            out.append(str(i))
        out.append(f"{_stamp(page[0].start, sep)} --> {_stamp(page[-1].end, sep)}")
        out += [text, ""]
    return "\n".join(out)


def _source_words(words: list[Word]) -> list[TimedWord]:
    timed = [TimedWord(w.start, w.end, clean_text(w.text)) for w in words]
    return [w for w in timed if w.text]


def subtitles(ws: Workspace, fmt: SubtitleFormat = "srt", clip: str | None = None) -> Path:
    """Write subtitles and return the file.

    Args:
        ws: A project with a transcript.
        fmt: ``"srt"`` or ``"vtt"``.
        clip: A clip id: subtitles in that clip's time (``clips/<id>/captions.srt``),
            with any hand edits and romanization the clip's captions have. None: the
            whole video (``subtitles.srt``).

    Raises:
        FileNotFoundError: No transcript, or no such clip.
    """
    if clip is None:
        tpath = ws.path("transcript.json")
        if not tpath.exists():
            raise FileNotFoundError("this project has no transcript yet; run it first")
        transcript = read_model(tpath, Transcript)
        text = format_cues(_source_words(transcript.words()), fmt)
        out = ws.path(f"subtitles.{fmt}")
    else:
        ppath = ws.path(f"plans/{clip}.json")
        if not ppath.exists():
            raise FileNotFoundError(f"no clip {clip!r} in this project")
        plan = read_model(ppath, EditPlan)
        words = plan.captions.shown_words() if plan.captions is not None else []
        text = format_cues(output_words(words, plan.segments), fmt)
        out = ws.path(f"clips/{clip}/captions.{fmt}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


def whole_video_selection(ws: Workspace, shape: Shape) -> Selection:
    """A selection holding the whole video as the one clip to render."""
    duration = read_model(ws.path("source.json"), SourceInfo).duration
    candidate = Candidate(
        id="full",
        kind=ClipKind.SHORT if shape == "short" else ClipKind.LONG,
        start=0.0,
        end=round(duration, 3),
        peak=round(duration / 2, 3),
        signal_score=0.0,
        score=0.0,
        why=WhyRecord(
            peak_time=round(duration / 2, 3),
            fused_at_peak=0.0,
            agreeing_signals=[],
            boundary_notes=["the whole video (buckclips caption)"],
        ),
    )
    note = "Whole video, captioned (buckclips caption): no moments were picked."
    if shape == "short":
        return Selection.new(short=[candidate], notes=[note])
    return Selection.new(long=[candidate], notes=[note])


def caption_stages() -> tuple[tuple[Stage, ...], tuple[Stage, ...]]:
    """The stages before the selection (ingest, transcribe) and after it."""
    from buckclips.ingest import INGEST_STAGES
    from buckclips.ingest.ranges import RANGES
    from buckclips.layout import LAYOUT
    from buckclips.package import PACKAGE
    from buckclips.render import PLAN, RENDER
    from buckclips.transcribe import TRANSCRIBE

    return (*INGEST_STAGES, TRANSCRIBE), (LAYOUT, PLAN, RANGES, RENDER, PACKAGE)


def write_whole_video_selection(ws: Workspace, shape: Shape) -> None:
    """Make the whole video the project's one selected clip (after transcribing)."""
    write_model(ws.path("selection.json"), whole_video_selection(ws, shape))


def clip_format(shape: Shape) -> ClipFormat:
    return ClipFormat.SHORT_9X16 if shape == "short" else ClipFormat.LONG_16X9


def caption_whole_video(
    ws: Workspace,
    settings: Settings,
    shape: Shape = "short",
    *,
    progress: ProgressCallback = ignore_progress,
) -> None:
    """Transcribe ``ws`` and render the whole video with burned-in captions.

    Raises:
        PipelineError: A stage failed.
    """
    from buckclips.actions import run_source

    before, after = caption_stages()
    run_source(ws, settings, before, progress=progress)
    write_whole_video_selection(ws, shape)
    run_source(ws, settings, after, progress=progress)
