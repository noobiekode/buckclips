"""The ``detect.candidates`` stage: signals → fused score → candidate clips."""

from __future__ import annotations

import math
from pathlib import Path

from buckclips.detect.candidates import (
    auto_long_count,
    auto_short_count,
    long_candidates,
    short_candidates,
)
from buckclips.detect.fusion import fuse
from buckclips.detect.snap import EditPoints
from buckclips.detect.timeline_html import render_timeline_html
from buckclips.models import SourceInfo, Transcript
from buckclips.models.candidates import Candidates, Timeline
from buckclips.models.signals import SignalEvent, SignalIndex, SignalSeries
from buckclips.pipeline import Stage, StageContext, read_model, write_model
from buckclips.pipeline.io import write_text_atomic

CANDIDATES_JSON = "candidates.json"
TIMELINE_JSON = "timeline.json"
TIMELINE_HTML = "timeline.html"


def wanted_counts(ctx: StageContext, duration: float) -> tuple[int, int]:
    """Number of short and long clips to deliver."""
    cfg = ctx.settings.detect
    n_short = auto_short_count(duration) if cfg.short.count == "auto" else int(cfg.short.count)
    n_long = auto_long_count(duration) if cfg.long.count == "auto" else int(cfg.long.count)
    return n_short, n_long


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    cfg = ctx.settings.detect
    source = read_model(ws.path("source.json"), SourceInfo)
    index = read_model(ws.path("signals/index.json"), SignalIndex)
    signals: dict[str, SignalSeries] = {
        name: read_model(ws.path(f"signals/{name}.json"), SignalSeries) for name in index.signals
    }
    transcript_path = ws.path("transcript.json")
    transcript = read_model(transcript_path, Transcript) if transcript_path.exists() else None

    n_bins = math.ceil(index.duration / index.hop_s)
    fusion = fuse(signals, cfg, n_bins, index.hop_s)
    notes = []
    if not fusion.strengths:
        ctx.warn("no usable signals; cannot find highlights")
    if fusion.chat_lag_s is not None:
        notes.append(f"chat lag {fusion.chat_lag_s:.1f}s ({fusion.chat_lag_note})")
    missing = [n for n, w in cfg.effective_weights().items() if w > 0 and n not in fusion.strengths]
    if missing:
        notes.append("signals not available for this VOD: " + ", ".join(sorted(missing)))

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

    n_short, n_long = wanted_counts(ctx, source.duration)
    limit = round(n_short * cfg.short.candidate_multiplier)
    shorts = short_candidates(fusion, cfg, points, events, source.duration, limit)
    longs = long_candidates(fusion, cfg, points, events, source.chapters, source.duration,
                            int(n_long * 2))  # fmt: skip
    if n_short and len(shorts) < n_short:
        notes.append(f"only {len(shorts)} short candidates found (wanted {n_short})")

    timeline = Timeline.new(
        hop_s=index.hop_s,
        chat_lag_s=fusion.chat_lag_s,
        weights=fusion.weights,
        strengths={n: [round(float(v), 4) for v in s] for n, s in fusion.strengths.items()},
        static=None if fusion.static is None else [float(v) for v in fusion.static],
        fused=[round(float(v), 4) for v in fusion.fused],
    )
    cands = Candidates.new(short=shorts, long=longs, notes=notes)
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
)


def timeline_path(workspace_root: Path) -> Path:
    return workspace_root / TIMELINE_HTML
