"""The ``plan`` stage: selected candidates become edit plans (ADR 0004, 0023).

Each plan gets one segment (the candidate's range), a layout (9:16 crop following
the action for shorts, letterboxed fit for long clips), the transcript words it
covers (burned in from milestone A8) and the loudness targets.
"""

from __future__ import annotations

import re

from buckclips.config import Settings
from buckclips.media import find_tools
from buckclips.models import (
    AudioPlan,
    CaptionPlan,
    ClipFormat,
    CropKey,
    EditPlan,
    Layout,
    MediaFiles,
    PlanEntry,
    PlanIndex,
    Provenance,
    TimeRange,
    Transcript,
    VideoStream,
    Word,
)
from buckclips.models.candidates import Candidate, Selection
from buckclips.pipeline import Stage, StageContext, read_model, write_model
from buckclips.render.reframe import crop_fraction, motion_track

PLANS_DIR = "plans"
PLAN_INDEX = "plans/index.json"


def plan_path(clip_id: str) -> str:
    return f"{PLANS_DIR}/{clip_id}.json"


def _safe_id(raw: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-") or "clip"
    clip_id, n = base, 2
    while clip_id in used:
        clip_id, n = f"{base}-{n}", n + 1
    used.add(clip_id)
    return clip_id


def source_video(media: MediaFiles) -> VideoStream | None:
    """Video facts of the full-quality source, else of the proxy (same aspect)."""
    for info in (media.source_media, media.proxy_media):
        if info is not None and info.video is not None:
            return info.video
    return None


def words_in(transcript: Transcript | None, r: TimeRange) -> list[Word]:
    """Words overlapping ``r`` (captions keep source times; the renderer maps them)."""
    if transcript is None:
        return []
    return [w for w in transcript.words() if w.end > r.start and w.start < r.end]


def build_layout(
    ctx: StageContext, media: MediaFiles, video: VideoStream, fmt: ClipFormat, r: TimeRange
) -> Layout:
    """Fit for long clips (and sources already as narrow as the output); crop otherwise."""
    settings = ctx.settings.render
    frac = crop_fraction(video.width, video.height, fmt.aspect)
    if fmt is ClipFormat.LONG_16X9 or frac >= 1.0:
        return Layout(kind="fit")
    centre = [CropKey(t=r.start, x=0.5)]
    if settings.short_crop == "center" or media.proxy is None:
        return Layout(kind="crop", crop_track=centre, tracking="center")
    tools = find_tools(ctx.settings.paths.ffmpeg, ctx.settings.paths.ffprobe)
    try:
        track = motion_track(
            tools,
            ctx.workspace.path(media.proxy),
            r.start,
            r.end,
            video.width,
            video.height,
            half_width=frac / 2,
            dead_zone=settings.crop_dead_zone,
            max_speed=settings.crop_max_speed,
        )
    except Exception as exc:  # tracking is a nicety; a centred crop is still a clip
        ctx.warn(f"motion tracking failed ({exc}); using a centred crop")
        return Layout(kind="crop", crop_track=centre, tracking="center")
    return Layout(kind="crop", crop_track=track, tracking="motion")


def make_plan(
    ctx: StageContext,
    c: Candidate,
    clip_id: str,
    fmt: ClipFormat,
    media: MediaFiles,
    video: VideoStream,
    transcript: Transcript | None,
) -> EditPlan:
    """Edit plan for one selected candidate."""
    r = TimeRange(start=c.start, end=c.end)
    rs = ctx.settings.render
    words = words_in(transcript, r)
    group = "short" if fmt is ClipFormat.SHORT_9X16 else "long"
    return EditPlan.new(
        id=clip_id,
        format=fmt,
        segments=[r],
        layout=build_layout(ctx, media, video, fmt, r),
        captions=CaptionPlan(words=words) if words else None,
        audio=AudioPlan(target_lufs=rs.target_lufs, true_peak_db=rs.true_peak_db, lra=rs.lra),
        provenance=Provenance(
            candidate_id=c.id,
            score=c.score,
            categories=c.categories,
            why_ref=f"selection.json#{group}/{c.id}",
        ),
    )


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    selection = read_model(ws.path("selection.json"), Selection)
    media = read_model(ws.path("media.json"), MediaFiles)
    tpath = ws.path("transcript.json")
    transcript = read_model(tpath, Transcript) if tpath.exists() else None
    plans_dir = ws.path(PLANS_DIR)
    plans_dir.mkdir(parents=True, exist_ok=True)

    video = source_video(media)
    index = PlanIndex.new()
    if video is None:
        index.notes.append("The source has no video track, so there is nothing to render.")
        ctx.warn(index.notes[-1])
        write_model(ws.path(PLAN_INDEX), index)
        return

    work = [(c, ClipFormat.SHORT_9X16) for c in selection.short]
    work += [(c, ClipFormat.LONG_16X9) for c in selection.long]
    used: set[str] = set()
    for i, (c, fmt) in enumerate(work):
        ctx.progress(i / max(1, len(work)), f"planning {c.id}")
        clip_id = _safe_id(c.id, used)
        plan = make_plan(ctx, c, clip_id, fmt, media, video, transcript)
        write_model(ws.path(plan_path(clip_id)), plan)
        index.plans.append(PlanEntry(id=clip_id, path=plan_path(clip_id), format=fmt,
                                     score=c.score))  # fmt: skip

    # Plans from an earlier selection would otherwise be rendered again.
    for stale in plans_dir.glob("*.json"):
        if stale.name != "index.json" and stale.stem not in used:
            stale.unlink()
    if not work:
        index.notes.append("No clips were selected.")
    write_model(ws.path(PLAN_INDEX), index)


def _plan_settings(settings: Settings) -> object:
    """Only the render settings that change plans.

    Using the whole ``render`` section would regenerate (and so overwrite hand-edited)
    plans when, say, the encoder changes, which only affects rendering.
    """
    r = settings.render
    return {
        "short_crop": r.short_crop,
        "crop_dead_zone": r.crop_dead_zone,
        "crop_max_speed": r.crop_max_speed,
        "loudness": [r.target_lufs, r.true_peak_db, r.lra],
    }


PLAN = Stage(
    name="plan",
    run=_run,
    inputs=("selection.json", "transcript.json", "media.json"),
    outputs=(PLAN_INDEX,),
    extra_key=_plan_settings,
)
