"""The end-of-stream "best of" pass (ADR 0027, L5).

The whole recording becomes one normal VOD project, ``live/projects/best``, cut from
the segments by stream copy. The usual stages then rank everything together, at
full render quality and with the normal per-run AI cap and clip counts (by length):
the best moments of the stream, not just of each 5-minute window.

Transcribing hours again would waste time and heat. When the smart windows already
transcribed the whole stream, their transcripts are **stitched** instead: each window
contributes the part after the previous window's end (windows overlap), mapped from
its file time to stream time and then to the best-of file's time. Any uncovered
stretch (e.g. a session recorded with ``--no-clips``) means a normal transcription.
"""

from __future__ import annotations

from collections.abc import Callable

from buckclips.config import Settings
from buckclips.live.windows import (
    PROJECTS,
    Stretch,
    cut_stretch,
    import_chat,
    load_segments,
    load_stretch,
    set_facecam,
)
from buckclips.media import FFmpegTools
from buckclips.models import FacecamInfo, Segment, Transcript, Word
from buckclips.pipeline import Workspace, read_model, run_pipeline, write_model
from buckclips.pipeline.events import ProgressCallback, ignore_progress
from buckclips.providers import CostMeter

BEST = "best"
_COVERAGE_SLACK_S = 2.0


def window_projects(ws: Workspace) -> list[Workspace]:
    """Smart-window sub-projects (``w001``, ``w002``…) with a transcript, in order."""
    root = ws.path(PROJECTS)
    if not root.exists():
        return []
    out = []
    for d in sorted(root.glob("w[0-9][0-9][0-9]")):
        project = Workspace(d)
        if project.path("transcript.json").exists() and project.path("stretch.json").exists():
            out.append(project)
    return out


def stitch_transcript(windows: list[Workspace], best: Stretch) -> Transcript | None:
    """The windows' transcripts as one transcript in ``best``'s file time.

    Returns None when the windows don't cover the whole of ``best`` (then the caller
    transcribes normally).
    """
    covered_to = best.offset
    segments: list[Segment] = []
    language = None
    model = backend = "stitched"
    for project in windows:
        stretch = load_stretch(project)
        if stretch.offset > covered_to + _COVERAGE_SLACK_S:
            return None  # a hole no window transcribed
        t = read_model(project.path("transcript.json"), Transcript)
        language = language or t.language
        model, backend = t.model, t.backend
        for seg in t.segments:
            s0, s1 = stretch.to_stream(seg.start), stretch.to_stream(seg.end)
            if s0 < covered_to:  # already taken from the previous (overlapping) window
                continue
            f0, f1 = best.to_file(s0), best.to_file(s1)
            if f0 is None or f1 is None or f1 <= f0:
                continue
            words = []
            for w in seg.words:
                w0, w1 = best.to_file(stretch.to_stream(w.start)), best.to_file(
                    stretch.to_stream(w.end))  # fmt: skip
                if w0 is not None and w1 is not None and w1 >= w0:
                    words.append(Word(start=round(w0, 3), end=round(w1, 3), text=w.text,
                                      prob=w.prob))  # fmt: skip
            segments.append(seg.model_copy(update={"start": round(f0, 3), "end": round(f1, 3),
                                                   "words": words}))  # fmt: skip
        covered_to = max(covered_to, stretch.end)
    if covered_to < best.end - _COVERAGE_SLACK_S:
        return None
    duration = best.pieces[-1][0] + best.pieces[-1][2] if best.pieces else best.end - best.offset
    return Transcript.new(language=language, backend=backend, model=model,
                          duration=round(duration, 3), segments=segments)  # fmt: skip


def session_facecam(ws: Workspace) -> FacecamInfo | None:
    """The facecam a smart window found (the first confident one), if any."""
    for project in window_projects(ws):
        path = project.path("facecam.json")
        if path.exists():
            cam = read_model(path, FacecamInfo)
            if cam.found and cam.box is not None and cam.confidence >= 0.6:
                return cam
    return None


def build_best_of(
    ws: Workspace,
    settings: Settings,
    tools: FFmpegTools,
    *,
    progress: ProgressCallback = ignore_progress,
    note: Callable[[str], None] | None = None,
) -> Workspace | None:
    """Make the best-of project for a finished live session and run it.

    Returns the project, or None when nothing was recorded.
    """
    from buckclips.pipeline.stages import default_stages
    from buckclips.transcribe import TRANSCRIBE

    say = note or (lambda m: None)
    segs = [s for s in load_segments(ws) if not s.deleted]
    if not segs:
        return None
    say("joining the recording (no re-encoding)")
    best = cut_stretch(ws, tools, BEST, segs[0].start, segs[-1].end + 1)
    if best is None:
        return None
    import_chat(ws, best)
    cam = session_facecam(ws)
    set_facecam(best, cam.box if cam else None, known=cam is not None)

    stitched = stitch_transcript(window_projects(ws), best)
    if stitched is not None:
        write_model(best.project.path("transcript.json"), stitched)
        say("reusing the windows' transcripts (no second transcription)")
    else:
        say("transcribing the whole recording (no complete window transcripts)")
    stages = [s for s in default_stages() if stitched is None or s is not TRANSCRIBE]
    run_settings = settings.model_copy(deep=True)
    run_settings.render.quality = "high"
    run_settings.cost.confirm_above_usd = 1e9  # it was started on purpose; the cap holds
    meter = CostMeter(run_settings, best.project.path("llm_calls.jsonl"))
    run_pipeline(best.project, run_settings, stages, progress=progress,
                 resources={"cost_meter": meter})  # fmt: skip
    return best.project
