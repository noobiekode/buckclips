"""The ``render`` stage: every edit plan → ``clips/<id>/video.mp4`` (ADR 0005, 0023).

Rendering a plan is two FFmpeg runs over the same inputs: a fast audio-only pass
that measures loudness, then the real render, which applies the measured gain
linearly (two-pass ``loudnorm``; one pass would pump the volume). Clips whose plan,
source and render settings are unchanged are not re-rendered, so editing one plan
by hand re-renders only that clip.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path

from buckclips.config import Settings
from buckclips.media import (
    FFmpegTools,
    MediaToolError,
    find_tools,
    probe_media,
    run_ffmpeg_progress,
    select_encoder,
)
from buckclips.models import (
    EditPlan,
    Layout,
    PlanIndex,
    RangeFile,
    RenderedClip,
    RenderedClips,
    RenderSources,
)
from buckclips.models.edit_plan import UNTRACKED
from buckclips.pipeline import Stage, StageContext, Workspace, read_model, write_model
from buckclips.pipeline.io import write_json_atomic, write_text_atomic
from buckclips.render.captions import build_ass, fonts_dir
from buckclips.render.graph import (
    SourceFacts,
    crop_size,
    filter_graph,
    input_args,
    loudnorm_apply_filter,
    loudnorm_measure_filter,
    output_spec,
    parse_loudnorm,
    sendcmd_script,
)

CLIPS_DIR = "clips"
CLIPS_INDEX = "clips/index.json"


class RenderError(RuntimeError):
    """A plan can't be rendered as written (e.g. it reaches outside the media)."""


def clip_dir(clip_id: str) -> str:
    return f"{CLIPS_DIR}/{clip_id}"


def source_facts(tools: FFmpegTools, ws: Workspace, rng: RangeFile) -> SourceFacts:
    """Probe the file a plan renders from."""
    path = Path(rng.path) if Path(rng.path).is_absolute() else ws.path(rng.path)
    info = probe_media(tools, path)
    audio = info.main_audio()
    if info.video is None or audio is None:
        raise RenderError(f"{path.name} needs both a video and an audio track to render")
    return SourceFacts(
        path=path,
        offset=rng.offset,
        width=info.video.width,
        height=info.video.height,
        fps=info.video.fps,
        video_index=info.video.index,
        audio_index=audio.index,
    )


def render_key(plan: EditPlan, rng: RangeFile, settings: Settings, encoder: str,
               tools: FFmpegTools) -> str:  # fmt: skip
    """Changes whenever the rendered file would."""
    blob = json.dumps(
        {
            "plan": plan.model_dump(mode="json"),
            "range": rng.model_dump(mode="json"),
            "render": settings.section_dump("render")["render"],
            "captions": settings.section_dump("captions")["captions"],
            "libass": tools.has_libass,
            "encoder": encoder,
            "ffmpeg": tools.version,
            "renderer": RENDER.version,
        },
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


def render_plan(
    ws: Workspace,
    settings: Settings,
    plan: EditPlan,
    rng: RangeFile,
    *,
    out_path: Path | None = None,
    progress: Callable[[float], None] | None = None,
) -> RenderedClip:
    """Render one plan.

    Args:
        ws: Project workspace (side files go in ``clips/<id>/``).
        settings: Effective settings.
        plan: The plan to render.
        rng: Where its full-quality media is.
        out_path: Output file; defaults to ``clips/<id>/video.mp4``.
        progress: Optional ``fn(fraction)``.

    Raises:
        RenderError: The plan reaches outside the available media.
        MediaToolError: FFmpeg failed.
    """
    for seg in plan.segments:
        if not rng.covers(seg):
            raise RenderError(
                f"{plan.id}: segment {seg.start:.2f}-{seg.end:.2f}s is outside the media "
                f"available ({rng.start:.2f}-{rng.end:.2f}s). Re-run `buckclips run` so "
                "ingest.ranges fetches it."
            )
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    rs = settings.render
    encoder = select_encoder(tools, settings.resolved_cache_dir(), rs.encoder)
    src = source_facts(tools, ws, rng)
    out = output_spec(plan.format, src, rs.max_height, rs.max_fps)
    side = ws.path(clip_dir(plan.id))
    side.mkdir(parents=True, exist_ok=True)
    out_file = out_path or side / "video.mp4"
    report = progress or (lambda f: None)

    cmd_files: list[Path | None] = []
    lefts: list[float] = []
    for i, seg in enumerate(plan.segments):
        if plan.layout.kind in UNTRACKED:
            cmd_files.append(None)
            lefts.append(0.0)
            continue
        cw, _ = crop_size(plan.format, src, plan.layout)
        left, script = sendcmd_script(plan.layout.crop_track, seg, f"crop@c{i}", src.width, cw)
        lefts.append(left)
        cmd_file = side / f"crop{i}.cmd" if script else None
        if cmd_file is not None and script is not None:
            write_text_atomic(cmd_file, script)
        cmd_files.append(cmd_file)

    captions_file = _write_captions(ws, settings, plan, out.width, out.height, tools)

    inputs = input_args(plan, src)
    measure_graph = filter_graph(plan, src, out, cmd_files, lefts,
                                 loudnorm_measure_filter(plan), video=False)  # fmt: skip
    log = run_ffmpeg_progress(
        tools,
        [*inputs, "-filter_complex", measure_graph, "-map", "[aout]", "-f", "null", "-"],
        plan.duration,
        lambda f: report(0.1 * f),
    )
    measured = parse_loudnorm(log)
    graph = filter_graph(
        plan,
        src,
        out,
        cmd_files,
        lefts,
        loudnorm_apply_filter(plan, measured),
        captions=captions_file,
        fonts=fonts_dir() if captions_file else None,
    )
    tmp = out_file.with_name(out_file.stem + ".partial.mp4")
    args = [
        *inputs,
        "-filter_complex", graph,
        "-map", "[vout]", "-map", "[aout]",
        *encoder.video_args(quality=rs.quality),
        "-c:a", "aac", "-b:a", "192k",
        # moov atom first: the clip starts playing before it has fully downloaded
        "-movflags", "+faststart",
        "-t", f"{plan.duration:.3f}",
        str(tmp),
    ]  # fmt: skip
    run_ffmpeg_progress(tools, args, plan.duration, lambda f: report(0.1 + 0.9 * f))
    tmp.replace(out_file)  # a cancelled render never leaves a half-written video.mp4

    write_json_atomic(
        side / "render.json",
        {
            "encoder": encoder.name,
            "loudness_measured": measured,
            "filter_complex": graph,
            "inputs": inputs,
        },
    )
    inside = out_file.is_relative_to(ws.root)
    rel = out_file.relative_to(ws.root).as_posix() if inside else str(out_file)
    return RenderedClip(
        id=plan.id,
        path=rel,
        format=plan.format,
        width=out.width,
        height=out.height,
        fps=out.fps,
        duration=round(plan.duration, 3),
        encoder=encoder.name,
        key=render_key(plan, rng, settings, encoder.name, tools),
        captions_burned=captions_file is not None,
    )


def seam(layout: Layout) -> float | None:
    """Where stacked captions go: on the seam between cam and gameplay (the usual
    look, which keeps text off both the face and the action), or between the two
    people of a split, as a share of the height. None for other layouts, which use
    the configured position.
    """
    if layout.kind == "split":
        return 0.5  # between the two people
    if layout.kind != "stacked":
        return None
    return 1 - layout.cam_share if layout.cam_position == "bottom" else layout.cam_share


def _write_captions(
    ws: Workspace, settings: Settings, plan: EditPlan, width: int, height: int,
    tools: FFmpegTools,
) -> Path | None:  # fmt: skip
    """Write ``clips/<id>/captions.ass`` and return it, or None if not burning captions."""
    path = ws.path(clip_dir(plan.id)) / "captions.ass"
    if not settings.captions.enabled or not tools.has_libass:
        path.unlink(missing_ok=True)
        return None
    text = build_ass(plan, width, height, settings.captions, position=seam(plan.layout))
    if text is None:
        path.unlink(missing_ok=True)
        return None
    write_text_atomic(path, text)
    return path


def _scaled_progress(ctx: StageContext, i: int, total: int, label: str) -> Callable[[float], None]:
    def report(fraction: float) -> None:
        ctx.progress((i + fraction) / total, label)

    return report


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    settings = ctx.settings
    index = read_model(ws.path("plans/index.json"), PlanIndex)
    sources = read_model(ws.path("ranges.json"), RenderSources)
    out_index = ws.path(CLIPS_INDEX)
    previous = {c.id: c for c in read_model(out_index, RenderedClips).clips} \
        if out_index.exists() else {}  # fmt: skip
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    encoder = select_encoder(tools, settings.resolved_cache_dir(), settings.render.encoder)

    result = RenderedClips.new(notes=list(index.notes))
    captions_missing = False
    total = max(1, len(index.plans))
    for i, entry in enumerate(index.plans):
        plan = read_model(ws.path(entry.path), EditPlan)
        rng = sources.clips.get(entry.id)
        if rng is None:
            raise RenderError(f"no media recorded for {entry.id} in ranges.json")
        captions_missing |= plan.captions is not None and not tools.has_libass
        key = render_key(plan, rng, settings, encoder.name, tools)
        old = previous.get(entry.id)
        if old is not None and old.key == key and ws.path(old.path).exists():
            result.clips.append(old)
            continue
        label = f"rendering {entry.id}"
        ctx.progress(i / total, label)
        try:
            clip = render_plan(
                ws,
                settings,
                plan,
                rng,
                progress=_scaled_progress(ctx, i, total, label),
            )
        except MediaToolError as exc:
            raise RenderError(f"{entry.id}: {exc}") from exc
        result.clips.append(clip)

    keep = {c.id for c in result.clips}
    clips_root = ws.path(CLIPS_DIR)
    if clips_root.exists():
        for d in clips_root.iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d)  # clips from an earlier selection
    if captions_missing and settings.captions.enabled:
        msg = ("Captions were skipped: this FFmpeg has no libass. Run `buckclips doctor` "
               "for the one-line fix.")  # fmt: skip
        result.notes.append(msg)
        ctx.warn(msg)
    write_model(out_index, result)


def _encoder_key(settings: Settings) -> object:
    # The probed encoder can change without any setting changing (new ffmpeg build).
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    return {"ffmpeg": tools.version}


RENDER = Stage(
    name="render",
    run=_run,
    inputs=("plans", "ranges.json"),
    outputs=(CLIPS_INDEX,),
    config_sections=("render", "captions"),
    extra_key=_encoder_key,
)
