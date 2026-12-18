"""The ``detect.candidates`` stage: signals → fused score → candidate clips."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from buckclips.config import DetectSettings
from buckclips.detect.candidates import (
    categories_in,
    long_candidates,
    short_candidates,
    wanted_counts,
    why_at,
    within,
)
from buckclips.detect.find import Match, add_moments, moment_candidate, text_matches
from buckclips.detect.fusion import Fusion, fuse
from buckclips.detect.snap import EditPoints
from buckclips.detect.timeline_html import render_timeline_html
from buckclips.models import SourceInfo, Transcript
from buckclips.models.candidates import Candidate, Candidates, Timeline
from buckclips.models.signals import SignalEvent, SignalIndex, SignalSeries
from buckclips.pipeline import Stage, StageContext, Workspace, read_model, write_model
from buckclips.pipeline.io import write_text_atomic

CANDIDATES_JSON = "candidates.json"
TIMELINE_JSON = "timeline.json"
TIMELINE_HTML = "timeline.html"


@dataclass
class Analysis:
    """The fused score and edit points of a project, for building candidates."""

    fusion: Fusion
    points: EditPoints
    events: list[SignalEvent]
    signals: dict[str, SignalSeries]
    duration: float


def load_analysis(ws: Workspace, cfg: DetectSettings) -> Analysis:
    """Read a project's signals and transcript and fuse them (``detect.rank`` reuses it)."""
    index = read_model(ws.path("signals/index.json"), SignalIndex)
    signals: dict[str, SignalSeries] = {
        name: read_model(ws.path(f"signals/{name}.json"), SignalSeries) for name in index.signals
    }
    transcript_path = ws.path("transcript.json")
    transcript = read_model(transcript_path, Transcript) if transcript_path.exists() else None
    n_bins = math.ceil(index.duration / index.hop_s)
    fusion = fuse(signals, cfg, n_bins, index.hop_s)
    cuts_series = signals.get("video.cuts")
    cuts = [e.t for e in cuts_series.events] if cuts_series else []
    points = EditPoints.build(transcript, cuts)
    events: list[SignalEvent] = []
    if "transcript.cues" in signals:
        events += signals["transcript.cues"].events
    if "chat.hype" in signals:
        # chat reactions were typed after the moment they react to
        lag = fusion.chat_lag_s or 0.0
        events += [
            e.model_copy(update={"t": max(0.0, e.t - lag)}) for e in signals["chat.hype"].events
        ]
    return Analysis(fusion, points, events, signals, index.duration)


def moment_maker(
    an: Analysis, cfg: DetectSettings, duration: float
) -> Callable[[Match, str], Candidate | None]:
    """Builds a short candidate around a found moment (``detect.find``)."""

    def make(m: Match, cid: str) -> Candidate | None:
        cand = moment_candidate(m, cid, an.fusion, cfg, an.points, duration,
                                lambda p: why_at(an.fusion, p))  # fmt: skip
        if cand is not None:
            cand.categories = categories_in(an.events, cand.start, cand.end)
        return cand

    return make


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    cfg = ctx.settings.detect
    source = read_model(ws.path("source.json"), SourceInfo)
    transcript_path = ws.path("transcript.json")
    transcript = read_model(transcript_path, Transcript) if transcript_path.exists() else None
    an = load_analysis(ws, cfg)
    fusion, points, events = an.fusion, an.points, an.events
    notes = []
    if not fusion.strengths:
        ctx.warn("no usable signals; cannot find highlights")
    if fusion.chat_lag_s is not None:
        notes.append(f"chat lag {fusion.chat_lag_s:.1f}s ({fusion.chat_lag_note})")
    missing = [n for n, w in cfg.effective_weights().items() if w > 0 and n not in fusion.strengths]
    if missing:
        notes.append("signals not available for this VOD: " + ", ".join(sorted(missing)))

    n_short, n_long = wanted_counts(cfg, source.duration)
    limit = round(n_short * cfg.short.candidate_multiplier)
    shorts = short_candidates(fusion, cfg, points, events, source.duration, limit)
    longs = long_candidates(fusion, cfg, points, events, source.chapters, source.duration,
                            int(n_long * 2))  # fmt: skip
    if cfg.find.strip() and n_short:
        found = text_matches(transcript, cfg.find, limit=2 * n_short)
        shorts = add_moments(shorts, found, prefix="f",
                             make=moment_maker(an, cfg, source.duration),
                             max_overlap=cfg.short.max_overlap)  # fmt: skip
        if found:
            notes.append(f'looking for "{cfg.find.strip()}": its words are in the '
                         f"transcript in {len(found)} place(s)")  # fmt: skip
        elif transcript is None:
            notes.append(f'looking for "{cfg.find.strip()}": no transcript to search')
        else:
            notes.append(f'looking for "{cfg.find.strip()}": its words aren\'t in the '
                         "transcript; the AI (when set up) looks for it")  # fmt: skip
    if n_short and len(shorts) < n_short:
        notes.append(f"only {len(shorts)} short candidates found (wanted {n_short})")

    timeline = Timeline.new(
        hop_s=fusion.hop_s,
        chat_lag_s=fusion.chat_lag_s,
        weights=fusion.weights,
        strengths={n: [round(float(v), 4) for v in s] for n, s in fusion.strengths.items()},
        static=None if fusion.static is None else [float(v) for v in fusion.static],
        fused=[round(float(v), 4) for v in fusion.fused],
    )
    cands = Candidates.new(short=within(shorts, source.duration),
                           long=within(longs, source.duration), notes=notes)  # fmt: skip
    write_model(ws.path(TIMELINE_JSON), timeline)
    write_model(ws.path(CANDIDATES_JSON), cands)
    write_text_atomic(
        ws.path(TIMELINE_HTML),
        render_timeline_html(source.title, source.duration, timeline, cands),
    )


DETECT_CANDIDATES = Stage(
    name="detect.candidates",
    run=_run,
    inputs=("source.json", "transcript.json", "signals"),
    outputs=(CANDIDATES_JSON, TIMELINE_JSON, TIMELINE_HTML),
    config_sections=("detect",),
    version=4,  # 4: speech lifts the static penalty (talking heads aren't BRB screens)
)


def timeline_path(workspace_root: Path) -> Path:
    return workspace_root / TIMELINE_HTML
