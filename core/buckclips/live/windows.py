"""Turn stretches of a live recording into normal projects (ADR 0027, L3).

A stretch of the stream timeline is cut from the recorded segments with stream copy
(fast, lossless) into one MP4, and a **sub-project** is made from it under
``live/projects/<id>/``, exactly like a local-file VOD project. The existing stages
then do everything (ADR 0027: reuse, don't fork): transcription, signals, detection
and AI ranking for smart windows; layout, plan, render and package for both.

Sub-project times are file times; ``offset`` (the stream time of file time 0) maps
them back. Chat for the stretch is imported, shifted to file time. The session's
facecam, once found, is passed to every sub-project as an override, because a short
stretch is too uniform to find the cam reliably by itself.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from buckclips.config import Settings, load_settings
from buckclips.live.chat import chat_log
from buckclips.media import FFmpegTools
from buckclips.models import Box, SegmentRecord
from buckclips.models.candidates import Candidate, ClipKind, Selection, WhyRecord
from buckclips.pipeline import Workspace, write_model
from buckclips.pipeline.io import write_text_atomic

PROJECTS = "live/projects"


@dataclass(frozen=True)
class Stretch:
    """A cut-out piece of the stream."""

    project: Workspace
    file: Path
    offset: float  # stream time of the file's time 0
    end: float  # stream time of the file's end


def load_segments(ws: Workspace) -> list[SegmentRecord]:
    path = ws.path("live/segments.jsonl")
    if not path.exists():
        return []
    return [SegmentRecord.model_validate_json(line) for line in path.read_text().splitlines()
            if line.strip()]  # fmt: skip


def cut_stretch(ws: Workspace, tools: FFmpegTools, project_id: str, start: float,
                end: float) -> Stretch | None:  # fmt: skip
    """Cut stream time ``[start, end)`` (widened to whole segments) into a sub-project.

    Returns None when no recorded segment overlaps the stretch.
    """
    segs = [s for s in load_segments(ws) if not s.deleted and s.end > start and s.start < end]
    if not segs:
        return None
    root = ws.path(f"{PROJECTS}/{project_id}")
    root.mkdir(parents=True, exist_ok=True)
    listing = root / "segments.txt"
    # The concat demuxer joins the MPEG-TS pieces back into one stream; -c copy keeps it
    # lossless and fast (no decoding). Paths are absolute: the list lives elsewhere.
    write_text_atomic(listing, "".join(f"file '{ws.path(s.file).resolve()}'\n" for s in segs))
    media = root / "stretch.mp4"
    proc = subprocess.run(
        [str(tools.ffmpeg), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
         "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy",
         "-movflags", "+faststart", str(media)],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if proc.returncode != 0 or not media.exists():
        raise RuntimeError(f"could not cut {project_id}: {proc.stderr.strip()[-300:]}")
    project = Workspace.open_or_create(root, source=str(media.resolve()))
    return Stretch(project=project, file=media, offset=segs[0].start, end=segs[-1].end)


def import_chat(ws: Workspace, stretch: Stretch) -> None:
    """Write the stretch's chat, in file time, as the sub-project's chat import."""
    log = chat_log(ws, start=stretch.offset, end=stretch.end)
    if not log.messages:
        return
    rows = [json.dumps({"t": round(m.t - stretch.offset, 3), "author": m.author, "text": m.text,
                        "emotes": m.emotes, "kind": m.kind.value}, ensure_ascii=False)
            for m in log.messages]  # fmt: skip
    path = stretch.project.path("inputs/chat_import")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, "\n".join(rows) + "\n")


def set_facecam(stretch: Stretch, box: Box | None, known: bool) -> None:
    """Pass the session's facecam to a sub-project (``none`` when the session has none).

    When the session hasn't decided yet (``known`` False), nothing is written and the
    sub-project's own layout stage looks.
    """
    if not known:
        return
    path = stretch.project.path("inputs/facecam_override.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"box": box.model_dump()} if box else {"disabled": True}
    path.write_text(json.dumps(data))


def project_settings(base: Settings, *, quality: str, clips: int, budget_usd: float) -> Settings:
    """Settings for a sub-project: live render quality, clip count and AI budget."""
    data = base.model_dump(mode="json")
    data["render"]["quality"] = quality
    # Short chunks: the speech model is shared with drafts one chunk at a time, so a
    # draft never waits for a whole window's transcription.
    data["transcribe"]["chunk_minutes"] = 1
    data["detect"]["short"]["count"] = clips
    data["detect"]["long"]["count"] = 0
    data["cost"]["max_usd_per_run"] = round(budget_usd, 4)
    data["cost"]["confirm_above_usd"] = 1e9  # never ask mid-stream; the cap still holds
    return load_settings(overrides=data, environ={}, load_dotenv_file=False,
                         user_config=Path("/nonexistent"))  # fmt: skip


def draft_selection(stretch: Stretch, moment_t: float, before: float, after: float,
                    trigger: str, z: float) -> Selection:  # fmt: skip
    """A one-clip selection for a fast-path draft (file time), skipping detection."""
    start = max(0.0, moment_t - before - stretch.offset)
    end = min(stretch.end - stretch.offset, moment_t + after - stretch.offset)
    why = WhyRecord(peak_time=moment_t - stretch.offset, fused_at_peak=1.0,
                    agreeing_signals=[f"{trigger} spike (z {z:.1f})"])  # fmt: skip
    cand = Candidate(id="s01", kind=ClipKind.SHORT, start=round(start, 3), end=round(end, 3),
                     peak=round(moment_t - stretch.offset, 3), signal_score=1.0, score=1.0,
                     categories=["hype"] if trigger == "chat" else [], why=why)  # fmt: skip
    return Selection.new(short=[cand], notes=[f"live draft from a {trigger} spike"])


def span_selection(stretch: Stretch, start: float, end: float, note: str) -> Selection:
    """A one-clip selection covering stream time ``[start, end)`` exactly (file time)."""
    a = max(0.0, start - stretch.offset)
    b = min(stretch.end - stretch.offset, end - stretch.offset)
    why = WhyRecord(peak_time=(a + b) / 2, fused_at_peak=1.0, agreeing_signals=[note])
    cand = Candidate(id="s01", kind=ClipKind.SHORT, start=round(a, 3), end=round(b, 3),
                     peak=round((a + b) / 2, 3), signal_score=1.0, score=1.0, why=why)  # fmt: skip
    return Selection.new(short=[cand], notes=[note])


def write_selection(stretch: Stretch, selection: Selection) -> None:
    write_model(stretch.project.path("selection.json"), selection)
