"""The ``plan`` stage: selected candidates become edit plans (ADR 0004, 0023).

Each plan gets one segment (the candidate's range), a layout (9:16 crop following
the action for shorts, letterboxed fit for long clips), the transcript words it
covers (burned in from milestone A8) and the loudness targets.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from buckclips.config import Settings
from buckclips.layout.facecam import FaceDetector, YuNetDetector, face_in_box, read_frames
from buckclips.media import find_tools
from buckclips.models import (
    AudioPlan,
    Box,
    CaptionPlan,
    ClipFormat,
    CropKey,
    EditPlan,
    FacecamInfo,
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
from buckclips.pipeline import Stage, StageContext, Workspace, read_model, write_model
from buckclips.providers import (
    LLM,
    BudgetExceededError,
    ProviderError,
    ProviderUnavailableError,
    meter_from,
    provider_configured,
)
from buckclips.render import romanize
from buckclips.render.graph import cam_aspect, game_aspect, split_aspect
from buckclips.render.reframe import crop_fraction, motion_track
from buckclips.render.speakers import VERSION as SPEAKERS_VERSION
from buckclips.render.speakers import speaker_track, split_people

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


_CAM_MARGIN = 0.04


def cam_crop(facecam: Box, face: Box | None, aspect: float, src_w: int, src_h: int) -> Box:
    """The part of the facecam box shown in the layout, at the cam area's ``aspect``.

    Anchored on the face (eyes about 40 % down) when the face is known, so a box that
    is a little too generous never shows what's next to the cam; centred otherwise.
    """
    bx, by, bw, bh = (facecam.x * src_w, facecam.y * src_h, facecam.w * src_w,
                      facecam.h * src_h)  # fmt: skip
    # Stay a little inside the box: a detected edge a few pixels too far out shows a
    # strip of gameplay under the cam, which looks like a mistake.
    mx, my = bw * _CAM_MARGIN, bh * _CAM_MARGIN
    bx, by, bw, bh = bx + mx, by + my, bw - 2 * mx, bh - 2 * my
    w, h = bw, bw / aspect
    if face is not None:
        # Head-and-shoulders framing: about 3.2 face-heights tall, if the box allows.
        h = min(bh, max(face.h * src_h * 3.2, h if h <= bh else 0))
        w = h * aspect
    if w > bw:
        w, h = bw, bw / aspect
    if h > bh:
        h, w = bh, bh * aspect
    if face is not None:
        cx = (face.x + face.w / 2) * src_w
        cy = (face.y + face.h / 2) * src_h
        x, y = cx - w / 2, cy - 0.4 * h
    else:
        x, y = bx + (bw - w) / 2, by + (bh - h) / 2
    x = min(max(x, bx), bx + bw - w)
    y = min(max(y, by), by + bh - h)
    return Box.from_pixels(x, y, w, h, src_w, src_h)


class FacecamCheck:
    """Whether the facecam is on screen during a clip (streams switch scenes)."""

    def __init__(self, ctx: StageContext, media: MediaFiles, cam: FacecamInfo) -> None:
        self.ctx, self.media, self.cam = ctx, media, cam
        self._detector: FaceDetector | None = None

    def visible(self, r: TimeRange) -> bool:
        info = self.media.proxy_media
        if self.cam.source == "manual" or self.cam.box is None:
            return self.cam.box is not None  # the user said so
        if self.media.proxy is None or info is None or info.video is None:
            return True
        if self._detector is None:
            self._detector = YuNetDetector()
        tools = find_tools(self.ctx.settings.paths.ffmpeg, self.ctx.settings.paths.ffprobe)
        w, h = info.video.width, info.video.height
        times = [r.start + r.duration * q for q in (0.2, 0.5, 0.8)]
        frames = read_frames(tools, self.ctx.workspace.path(self.media.proxy), times, w, h)
        return any(face_in_box(self._detector.detect(f), self.cam.box, w, h) for _, f in frames)


def avoid_box(track: list[CropKey], box: Box, half_width: float) -> list[CropKey]:
    """Keep a full-height crop off a side overlay where the crop is narrow enough.

    The facecam is shown on its own in facecam layouts (and isn't the action in a
    plain crop), so a gameplay crop that slides over it would show it twice.
    """
    width = 2 * half_width
    if box.x >= 0.5 and box.x >= width:  # overlay on the right: crop must end before it
        hi = box.x - half_width
        return [k.model_copy(update={"x": min(k.x, hi)}) for k in track]
    if box.x + box.w <= 0.5 and 1 - (box.x + box.w) >= width:  # overlay on the left
        lo = box.x + box.w + half_width
        return [k.model_copy(update={"x": max(k.x, lo)}) for k in track]
    return track


def cam_options(kind: str, position: str, shape: str) -> dict[str, str]:
    """``cam_position`` and ``cam_shape`` a layout of ``kind`` can use.

    A position or shape the layout can't draw falls back to the plain one (a
    stacked cam is a full-width rectangle at the top or bottom; an inset cam never
    sits at the bottom, where the captions are).
    """
    if kind == "stacked":
        return {"cam_position": position if position in ("top", "bottom") else "top",
                "cam_shape": "rect"}  # fmt: skip
    if kind == "inset":
        return {"cam_position": "top" if position == "bottom" else position, "cam_shape": shape}
    return {"cam_position": "top", "cam_shape": "rect"}


def _speaker_track(
    ctx: StageContext,
    media: MediaFiles,
    video: VideoStream,
    r: TimeRange,
    frac: float,
    exclude: Box | None,
    words: Sequence[Word] | None,
    *,
    require_people: bool,
) -> list[CropKey] | None:
    """Crop keys following whoever talks, or None (no one on camera, or it failed)."""
    if media.proxy is None:
        return None
    tools = find_tools(ctx.settings.paths.ffmpeg, ctx.settings.paths.ffprobe)
    try:
        return speaker_track(
            tools,
            ctx.workspace.path(media.proxy),
            r.start,
            r.end,
            video.width,
            video.height,
            half_width=frac / 2,
            detector=YuNetDetector(),
            words=words,
            exclude=exclude,
            require_people=require_people,
        )
    except Exception as exc:  # optional: the motion crop still makes a good clip
        ctx.warn(f"speaker tracking failed ({exc}); following the action instead")
        return None


def _split_people(
    ctx: StageContext,
    media: MediaFiles,
    video: VideoStream,
    fmt: ClipFormat,
    r: TimeRange,
    exclude: Box | None,
) -> list[Box] | None:
    """The two people for a split layout, or None (not two people, or it failed)."""
    if media.proxy is None:
        return None
    tools = find_tools(ctx.settings.paths.ffmpeg, ctx.settings.paths.ffprobe)
    try:
        return split_people(tools, ctx.workspace.path(media.proxy), r.start, r.end,
                            video.width, video.height, aspect=split_aspect(fmt),
                            detector=YuNetDetector(), exclude=exclude)  # fmt: skip
    except Exception as exc:  # optional: the speaker crop still makes a good clip
        ctx.warn(f"finding two people for the split failed ({exc})")
        return None


def build_layout(
    ctx: StageContext,
    media: MediaFiles,
    video: VideoStream,
    fmt: ClipFormat,
    r: TimeRange,
    cam: FacecamInfo | None = None,
    check: FacecamCheck | None = None,
    words: Sequence[Word] | None = None,
) -> Layout:
    """Pick and fill the layout for one clip.

    Long clips are letterboxed (``fit``), as are sources already as narrow as the
    output. Shorts get the facecam layout (``render.short_layout``) when a facecam was
    found and is visible during the clip, otherwise a full-height ``crop``.
    ``short_layout = "split"`` stacks the two people of a podcast or a call, when both
    are on screen together for most of the clip (else the speaker crop). The
    gameplay crop follows the action, ignoring the facecam area, or the person
    talking (``render.short_crop``: ``speaker``, or ``auto`` when a full-frame crop
    shows people on camera, as in a podcast).
    """
    settings = ctx.settings.render
    if fmt is ClipFormat.LONG_16X9 or crop_fraction(video.width, video.height, fmt.aspect) >= 1:
        return Layout(kind="fit")
    if settings.short_layout == "blur":
        return Layout(kind="blur")
    if settings.short_layout == "split" and media.proxy is not None:
        box = cam.box if cam is not None and cam.found else None
        people = _split_people(ctx, media, video, fmt, r, box)
        if people is not None:
            return Layout(kind="split", people=people)
        ctx.warn(f"two people aren't on screen together {r.start:.0f}-{r.end:.0f}s; that "
                 "clip follows the speaker instead")  # fmt: skip
    kind: Literal["crop", "stacked", "inset"] = "crop"
    box = cam.box if cam is not None and cam.found else None
    if box is not None and settings.short_layout != "crop":
        if check is None or check.visible(r):
            kind = "inset" if settings.short_layout == "inset" else "stacked"
        else:
            ctx.warn(f"no facecam visible {r.start:.0f}-{r.end:.0f}s; that clip uses the crop")
    probe = Layout(kind="crop", crop_track=[CropKey(t=r.start, x=0.5)])
    if kind != "crop":
        probe = Layout(kind=kind, crop_track=probe.crop_track, facecam=box,
                       cam_share=settings.cam_share,
                       **cam_options(kind, settings.cam_position, settings.cam_shape))  # fmt: skip
    aspect = game_aspect(fmt, probe)
    frac = min(1.0, (video.height * aspect) / video.width)
    track = probe.crop_track
    tracking: Literal["center", "motion", "speaker"] = "center"
    mode = settings.short_crop
    can_track = media.proxy is not None and frac < 1.0
    if can_track and (mode == "speaker" or (mode == "auto" and kind == "crop")):
        speaker = _speaker_track(ctx, media, video, r, frac, box, words,
                                 require_people=mode == "auto")  # fmt: skip
        if speaker is not None:
            track, tracking = speaker, "speaker"
    if can_track and tracking == "center" and mode != "center":
        tools = find_tools(ctx.settings.paths.ffmpeg, ctx.settings.paths.ffprobe)
        try:
            track = motion_track(
                tools,
                ctx.workspace.path(media.proxy),  # type: ignore[arg-type]
                r.start,
                r.end,
                video.width,
                video.height,
                half_width=frac / 2,
                dead_zone=settings.crop_dead_zone,
                max_speed=settings.crop_max_speed,
                exclude=box,
            )
            tracking = "motion"
        except Exception as exc:  # tracking is a nicety; a centred crop is still a clip
            ctx.warn(f"motion tracking failed ({exc}); using a centred crop")
    if box is not None:
        track = avoid_box(track, box, frac / 2)
    if kind == "crop" or box is None or cam is None:
        return Layout(kind="crop", crop_track=track, tracking=tracking)
    shown = cam_crop(box, cam.face, cam_aspect(probe), video.width, video.height)
    return Layout(kind=kind, crop_track=track, tracking=tracking, facecam=shown,
                  cam_share=settings.cam_share,
                  **cam_options(kind, settings.cam_position, settings.cam_shape))  # fmt: skip


CropFollow = Literal["speaker", "action", "split"]


def retrack(root: Path, settings: Settings, plan: EditPlan, follow: CropFollow) -> Layout:
    """A clip's layout with its crop tracked again, following the speaker or the action.

    The clip editor uses it when someone picks "Follow speaker", "Follow action" or
    "Two speakers" (``split``: the two people in two bands).
    Following the speaker makes a full-frame ``crop``; following the action keeps a
    facecam layout's cam and re-tracks the gameplay under it.

    Raises:
        ValueError: The project has no video, or no one is on camera in the clip.
    """
    ws = Workspace(root)
    media = read_model(ws.path("media.json"), MediaFiles)
    video = source_video(media)
    if video is None or media.proxy is None:
        raise ValueError("This project has no video to track.")
    cam_path = ws.path("facecam.json")
    cam = read_model(cam_path, FacecamInfo) if cam_path.exists() else None
    box = cam.box if cam is not None and cam.found else None
    span = plan.span
    keep = plan.layout.kind in ("stacked", "inset") and follow == "action"
    layout = plan.layout if keep else Layout(kind="crop", crop_track=[CropKey(t=span.start, x=0.5)])
    frac = min(1.0, video.height * game_aspect(plan.format, layout) / video.width)
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    proxy = ws.path(media.proxy)
    if follow == "split":
        people = split_people(tools, proxy, span.start, span.end, video.width, video.height,
                              aspect=split_aspect(plan.format), detector=YuNetDetector(),
                              exclude=box)  # fmt: skip
        if people is None:
            raise ValueError("Two people aren't on screen together for most of this clip.")
        return Layout(kind="split", people=people)
    if follow == "speaker":
        words = plan.captions.words if plan.captions else None
        keys = speaker_track(tools, proxy, span.start, span.end, video.width, video.height,
                             half_width=frac / 2, detector=YuNetDetector(), words=words,
                             exclude=box)  # fmt: skip
        if keys is None:
            raise ValueError("No one is on camera in this clip, so there is no speaker to follow.")
        return layout.model_copy(update={"crop_track": keys, "tracking": "speaker"})
    r = settings.render
    keys = motion_track(tools, proxy, span.start, span.end, video.width, video.height,
                        half_width=frac / 2, dead_zone=r.crop_dead_zone,
                        max_speed=r.crop_max_speed, exclude=box)  # fmt: skip
    if box is not None:
        keys = avoid_box(keys, box, frac / 2)
    return layout.model_copy(update={"crop_track": keys, "tracking": "motion"})


def _hook(c: Candidate) -> str | None:
    """The ranking model's hook line for a candidate, if it wrote one."""
    hook = (c.why.llm or {}).get("hook")
    return str(hook).strip() or None if hook else None


def make_plan(
    ctx: StageContext,
    c: Candidate,
    clip_id: str,
    fmt: ClipFormat,
    media: MediaFiles,
    video: VideoStream,
    transcript: Transcript | None,
    cam: FacecamInfo | None = None,
    check: FacecamCheck | None = None,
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
        layout=build_layout(ctx, media, video, fmt, r, cam, check, words),
        captions=CaptionPlan(words=words) if words else None,
        audio=AudioPlan(target_lufs=rs.target_lufs, true_peak_db=rs.true_peak_db, lra=rs.lra),
        hook=_hook(c) if fmt is ClipFormat.SHORT_9X16 else None,
        provenance=Provenance(
            candidate_id=c.id,
            score=c.score,
            categories=c.categories,
            why_ref=f"selection.json#{group}/{c.id}",
        ),
    )


# A transcript is "Indic" for captions when this share of its letters is Indic script.
_INDIC_THRESHOLD = 0.3


def wants_roman(settings: Settings, transcript: Transcript | None) -> bool:
    """Whether caption words should be romanized for this project."""
    mode = settings.captions.script
    if mode == "native" or transcript is None:
        return False
    share = romanize.indic_share(transcript.words())
    return share > 0 if mode == "roman" else share >= _INDIC_THRESHOLD


class Romanizer:
    """Romanizes caption words: the ``package`` model first, rules as the fallback.

    The first LLM failure (no key, budget spent, provider error) switches the rest of
    the run to rules, with one warning, instead of failing or retrying every clip.
    """

    def __init__(self, ctx: StageContext) -> None:
        self.ctx = ctx
        self.llm: LLM | None = None
        self.reason: str | None = None
        llm = LLM(ctx.settings, meter_from(ctx.resources, ctx.settings,
                                           ctx.workspace.path("llm_calls.jsonl")))  # fmt: skip
        ok, why = llm.available("package")
        if ok:
            self.llm = llm
        else:
            self.reason = why

    def __call__(self, words: list[Word]) -> tuple[list[str], str]:
        if self.llm is None:
            return romanize.romanize_words(words), "rules"
        out: list[str] = []
        used_rules = False
        llm_batches = 0
        for i in range(0, len(words), romanize.BATCH):
            batch = words[i : i + romanize.BATCH]
            if self.llm is None:  # the budget ran out part-way through this clip
                out += romanize.romanize_words(batch)
                used_rules = True
                continue
            try:
                res = self.llm.complete_json(
                    "package",
                    stage=self.ctx.stage_name,
                    system=romanize.SYSTEM,
                    user=romanize.TASK.format(n=len(batch), words=romanize.numbered(batch)),
                    schema=romanize.romanized_schema(len(batch)),
                    # Measured ~14 output tokens per word (JSON quoting included);
                    # twice that leaves room for long words.
                    max_tokens=256 + len(batch) * romanize.TOKENS_PER_WORD,
                )
                out += [str(t).strip() for t in res.model_dump()["words"]]
                llm_batches += 1
            except (ProviderUnavailableError, BudgetExceededError) as exc:
                # No key or no budget: every later batch would fail the same way.
                self.llm = None
                self.reason = str(exc)
                self.ctx.warn(
                    f"romanized captions fall back to built-in rules ({exc}); English words "
                    "spelled in Devanagari may look odd"
                )
                out += romanize.romanize_words(batch)
                used_rules = True
            except ProviderError as exc:
                # A bad reply (truncated, miscounted after repairs, refused): only this
                # batch of words uses the rules.
                self.ctx.warn(f"romanized captions: {len(batch)} words use built-in rules ({exc})")
                out += romanize.romanize_words(batch)
                used_rules = True
        if not used_rules:
            return out, "llm"
        return out, "rules" if llm_batches == 0 else "mixed"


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

    cam_path = ws.path("facecam.json")
    cam = read_model(cam_path, FacecamInfo) if cam_path.exists() else None
    check = FacecamCheck(ctx, media, cam) if cam is not None and cam.found else None
    romanizer = Romanizer(ctx) if wants_roman(ctx.settings, transcript) else None
    if romanizer is not None and romanizer.llm is None:
        ctx.warn(f"romanized captions use built-in rules: {romanizer.reason}")

    work = [(c, ClipFormat.SHORT_9X16) for c in selection.short]
    work += [(c, ClipFormat.LONG_16X9) for c in selection.long]
    used: set[str] = set()
    for i, (c, fmt) in enumerate(work):
        ctx.progress(i / max(1, len(work)), f"planning {c.id}")
        clip_id = _safe_id(c.id, used)
        plan = make_plan(ctx, c, clip_id, fmt, media, video, transcript, cam, check)
        if romanizer is not None and plan.captions is not None and plan.captions.words:
            display, source = romanizer(plan.captions.words)
            plan.captions = plan.captions.model_copy(
                update={"display": display, "display_source": source}
            )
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
        "caption_script": settings.captions.script,
        "package_model": settings.models.package,
        "package_ready": provider_configured(settings.models.package, settings),
        "short_crop": r.short_crop,
        "speakers": SPEAKERS_VERSION if r.short_crop in ("auto", "speaker") else None,
        "short_layout": r.short_layout,
        "cam_share": r.cam_share,
        "cam_position": r.cam_position,
        "cam_shape": r.cam_shape,
        "crop_dead_zone": r.crop_dead_zone,
        "crop_max_speed": r.crop_max_speed,
        "loudness": [r.target_lufs, r.true_peak_db, r.lra],
    }


PLAN = Stage(
    name="plan",
    run=_run,
    inputs=("selection.json", "transcript.json", "media.json", "facecam.json"),
    outputs=(PLAN_INDEX,),
    extra_key=_plan_settings,
    version=4,  # 2: romanization budget; 3: cam crop margin; 4: 60-word batches
)
