"""Edit plan → FFmpeg arguments (ADR 0005). Pure functions, no subprocesses.

One FFmpeg run renders one clip. Every segment is its own input, opened with an
input-side ``-ss`` so a clip from hour five of a VOD doesn't decode five hours to
get there; with re-encoding, FFmpeg then discards frames up to the exact time, so
cuts are frame-accurate. The graph for a two-segment 9:16 clip looks like::

    [0:0]setpts=PTS-STARTPTS,sendcmd=f=crop0.cmd,crop@c0=…,scale=…,setsar=1,fps=…,format=yuv420p[v0];
    [0:1]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[a0];
    [1:0]… [v1]; [1:1]… [a1];
    [v0][a0][v1][a1]concat=n=2:v=1:a=1[vout][acat];
    [acat]loudnorm=…:linear=true,aresample=48000[aout]

Moving crops are driven by ``sendcmd`` files holding only change points. Each
command sets the crop's ``x`` to a linear ramp *expression* in ``t``, which ``crop``
evaluates per frame, so pans are smooth without one command per frame.
"""

from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass
from pathlib import Path

from buckclips.media import escape_filter_value
from buckclips.models import ClipFormat, CropKey, EditPlan, Layout, TimeRange

AUDIO_RATE = 48000


@dataclass(frozen=True)
class SourceFacts:
    """What the renderer needs to know about the file a plan renders from."""

    path: Path
    offset: float  # source_t = file_t + offset
    width: int
    height: int
    fps: float
    video_index: int
    audio_index: int


@dataclass(frozen=True)
class OutputSpec:
    width: int
    height: int
    fps: float


def _even(v: float) -> int:
    return max(2, round(v / 2) * 2)


def output_spec(
    fmt: ClipFormat, src: SourceFacts, max_short_side: int, max_fps: float
) -> OutputSpec:
    """Output size and frame rate.

    The shorter output side is ``min(max_short_side, source height)``: a 1080p source
    gives 1920x1080 long clips and 1080x1920 shorts (a 9:16 crop of 1080p is only
    608 px wide, so shorts are upscaled to the platform standard), while a 720p
    source is never inflated to 1080p.
    """
    short = _even(min(max_short_side, src.height))
    aw, ah = fmt.aspect
    w, h = (short, _even(short * ah / aw)) if aw < ah else (_even(short * aw / ah), short)
    fps = min(src.fps, max_fps) if src.fps > 0 else min(30.0, max_fps)
    return OutputSpec(width=w, height=h, fps=round(fps, 3))


# Inset layout: the cam is this share of the output width, 4:3, near the top.
INSET_WIDTH = 0.46
INSET_ASPECT = 4 / 3
INSET_TOP = 0.05
# A cam in a top corner is smaller (it sits over more of the action) and this far
# from the side; a circle cam is this share of the width across.
CORNER_WIDTH = 0.36
CORNER_MARGIN = 0.04
CIRCLE_WIDTH = 0.38


@dataclass(frozen=True)
class Composition:
    """Where gameplay and the facecam go in the output, in output pixels."""

    game_w: int
    game_h: int
    game_y: int
    cam: tuple[int, int, int, int] | None  # x, y, w, h


def composition(layout: Layout, out: OutputSpec) -> Composition:
    """Output regions for a layout (stacked: cam band; inset: cam overlay)."""
    if layout.kind == "stacked":
        cam_h = _even(out.height * layout.cam_share)
        game_h = out.height - cam_h
        if layout.cam_position == "bottom":
            return Composition(out.width, game_h, 0, (0, game_h, out.width, cam_h))
        return Composition(out.width, game_h, cam_h, (0, 0, out.width, cam_h))
    if layout.kind == "inset":
        corner = layout.cam_position in ("top_left", "top_right")
        if layout.cam_shape == "circle":
            cw = ch = _even(out.width * CIRCLE_WIDTH)
        else:
            cw = _even(out.width * (CORNER_WIDTH if corner else INSET_WIDTH))
            ch = _even(cw / INSET_ASPECT)
        margin = _even(out.width * CORNER_MARGIN)
        if layout.cam_position == "top_left":
            x = margin
        elif layout.cam_position == "top_right":
            x = out.width - cw - margin
        else:
            x = (out.width - cw) // 4 * 2
        return Composition(out.width, out.height, 0, (x, _even(out.height * INSET_TOP), cw, ch))
    return Composition(out.width, out.height, 0, None)


def game_aspect(fmt: ClipFormat, layout: Layout) -> float:
    """Width/height of the gameplay area (the source crop must match it)."""
    aw, ah = fmt.aspect
    if layout.kind == "stacked":
        return (aw / ah) / (1 - layout.cam_share)
    if layout.kind == "split":
        return split_aspect(fmt)
    return aw / ah


def split_aspect(fmt: ClipFormat) -> float:
    """Width/height of one band of a split layout (half the output's height)."""
    aw, ah = fmt.aspect
    return 2 * aw / ah


def cam_aspect(layout: Layout) -> float:
    """Width/height of the facecam area in the output (for cropping the cam)."""
    if layout.kind == "stacked":
        return (9 / 16) / layout.cam_share
    if layout.cam_shape == "circle":
        return 1.0
    return INSET_ASPECT


def fit_box(x: int, y: int, w: int, h: int, aspect: float) -> tuple[int, int, int, int]:
    """The largest part of a pixel box at ``aspect``: centred across, 40 % down.

    A cam box made for one layout keeps its framing in another (stacked to a
    circle, say) instead of being stretched.
    """
    if w / h > aspect:
        nw = _even(min(w, h * aspect))
        return x + (w - nw) // 2, y, nw, h
    nh = _even(min(h, w / aspect))
    return x, y + round((h - nh) * 0.4), w, nh


def crop_size(fmt: ClipFormat, src: SourceFacts, layout: Layout | None = None) -> tuple[int, int]:
    """Full-height gameplay crop window, in source pixels."""
    aspect = game_aspect(fmt, layout) if layout is not None else fmt.aspect[0] / fmt.aspect[1]
    return min(src.width, _even(src.height * aspect)), src.height


def x_at(track: list[CropKey], t: float, *, before: bool = False) -> float:
    """Crop centre (0..1) at source time ``t``: linear between keys, held outside.

    Two keys at the same time are a hard cut. At that moment the window is at the
    second key's position, or at the first one's with ``before`` (the value just
    before the cut).
    """
    if t < track[0].t:
        return track[0].x
    if t > track[-1].t:
        return track[-1].x
    same = [k for k in track if k.t == t]
    if same:
        return (same[0] if before else same[-1]).x
    for a, b in itertools.pairwise(track):
        if a.t < t < b.t:
            return a.x + (b.x - a.x) * (t - a.t) / (b.t - a.t)
    return track[-1].x


def _left_px(centre: float, src_w: int, crop_w: int) -> float:
    return min(max(centre * src_w - crop_w / 2, 0.0), float(src_w - crop_w))


def sendcmd_script(
    track: list[CropKey], seg: TimeRange, target: str, src_w: int, crop_w: int
) -> tuple[float, str | None]:
    """Crop commands for one segment.

    Returns:
        ``(initial_left_px, script)``. ``script`` is None when the window doesn't
        move during the segment. Times in the script are segment-relative (the
        segment's frames are re-timed to start at 0 before ``sendcmd``).
    """
    points = sorted({seg.start, *[k.t for k in track if seg.start < k.t < seg.end], seg.end})
    # Each stretch runs from the position just after its start to the one just
    # before its end, so a hard cut (two keys at one time) never becomes a pan.
    starts = [_left_px(x_at(track, t), src_w, crop_w) for t in points]
    ends = [_left_px(x_at(track, t, before=True), src_w, crop_w) for t in points]
    initial = starts[0]
    seen = starts[:-1] + ends[1:]  # positions inside the segment
    if max(seen) - min(seen) < 0.5:
        return initial, None
    lines = []
    for j in range(len(points) - 1):
        ta, tb, xa, xb = points[j], points[j + 1], starts[j], ends[j + 1]
        rel_a, dur = ta - seg.start, tb - ta
        if abs(xb - xa) < 0.5:
            expr = f"{xa:.2f}"
        else:
            # No commas or semicolons allowed: they separate sendcmd commands/intervals.
            expr = f"{xa:.2f}+({xb - xa:.2f})*(t-{rel_a:.3f})/{dur:.3f}"
        lines.append(f"{rel_a:.3f} {target} x {expr};")
    return initial, "\n".join(lines) + "\n"


def segment_video(
    plan: EditPlan,
    seg_index: int,
    src: SourceFacts,
    out: OutputSpec,
    cmd_file: Path | None,
    crop_left: float,
) -> str:
    """Filter chains taking segment ``seg_index``'s video to the label ``[v<i>]``."""
    i = seg_index
    head = f"[{i}:{src.video_index}]setpts=PTS-STARTPTS"
    # Square pixels and one constant frame rate per segment, so concat accepts them
    # and phones don't stutter on variable-frame-rate OBS captures.
    tail = f"setsar=1,fps={out.fps:g},format=yuv420p[v{i}]"
    layout = plan.layout
    if layout.kind == "fit":
        # Letterbox: scale to fit inside the output, then pad to the exact size.
        return (
            f"{head},scale={out.width}:{out.height}:force_original_aspect_ratio=decrease"
            f":flags=lanczos,pad={out.width}:{out.height}:(ow-iw)/2:(oh-ih)/2:color=black,{tail}"
        )
    if layout.kind == "blur":
        # The whole frame over a blurred, zoomed copy of itself. The copy is blurred
        # small (cheap) and scaled back up; slightly darkened so the frame stands out.
        bw, bh = _even(out.width / 4), _even(out.height / 4)
        bg = (
            f"scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
            f"boxblur=8:2,eq=brightness=-0.12,scale={out.width}:{out.height},setsar=1"
        )
        fg = (
            f"scale={out.width}:{out.height}:force_original_aspect_ratio=decrease"
            ":flags=lanczos,setsar=1"
        )
        return (
            f"{head},split=2[b{i}][f{i}];[b{i}]{bg}[bb{i}];[f{i}]{fg}[ff{i}];"
            f"[bb{i}][ff{i}]overlay=x=(W-w)/2:y=(H-h)/2,{tail}"
        )
    if layout.kind == "split":
        # Two copies of the frame, each cut around one person, stacked.
        top_h = _even(out.height / 2)
        bands = []
        for j, (person, band_h) in enumerate(zip(layout.people, (top_h, out.height - top_h),
                                                  strict=True)):  # fmt: skip
            px, py, pw, ph = fit_box(*person.to_pixels(src.width, src.height),
                                     out.width / band_h)  # fmt: skip
            scale = f"scale={out.width}:{band_h}:flags=lanczos,setsar=1"
            bands.append(f"[p{i}{j}]crop={pw}:{ph}:{px}:{py},{scale}[ps{i}{j}]")
        return (
            f"{head},split=2[p{i}0][p{i}1];{bands[0]};{bands[1]};"
            f"[ps{i}0][ps{i}1]vstack=inputs=2,{tail}"
        )
    comp = composition(layout, out)
    cw, ch = crop_size(plan.format, src, layout)
    game = []
    if cmd_file is not None:
        game.append(f"sendcmd=f={escape_filter_value(str(cmd_file))}")
    # Named instance so sendcmd can address this segment's crop.
    game.append(f"crop@c{i}=w={cw}:h={ch}:x={crop_left:.2f}:y=0")
    game.append(f"scale={comp.game_w}:{comp.game_h}:flags=lanczos,setsar=1")
    if layout.kind == "crop" or comp.cam is None or layout.facecam is None:
        return f"{head},{','.join(game)},{tail}"
    # Two copies of the frame: one cropped to the gameplay, one to the facecam.
    cx, cy, cam_w, cam_h = comp.cam
    fx, fy, fw, fh = fit_box(*layout.facecam.to_pixels(src.width, src.height), cam_w / cam_h)
    cam = f"crop={fw}:{fh}:{fx}:{fy},scale={cam_w}:{cam_h}:flags=lanczos,setsar=1"
    if layout.kind == "inset" and layout.cam_shape == "circle":
        # Transparent outside the circle, so only a round cam is laid over the game.
        r = cam_w / 2
        cam += (
            ",format=yuva420p,geq=lum='p(X,Y)':cb='p(X,Y)':cr='p(X,Y)'"
            f":a='if(lte(hypot(X-{r:g},Y-{r:g}),{r - 1:g}),255,0)'"
        )
    split = f"{head},split=2[g{i}][c{i}];[g{i}]{','.join(game)}[gs{i}];[c{i}]{cam}[cs{i}]"
    if layout.kind == "stacked":
        order = f"[gs{i}][cs{i}]" if layout.cam_position == "bottom" else f"[cs{i}][gs{i}]"
        return f"{split};{order}vstack=inputs=2,{tail}"
    return f"{split};[gs{i}][cs{i}]overlay=x={cx}:y={cy},{tail}"


def audio_chain() -> str:
    # One rate and layout for every segment (concat requires it); mono sources are
    # upmixed so the output always has the stereo track platforms expect.
    return f"asetpts=PTS-STARTPTS,aresample={AUDIO_RATE},aformat=channel_layouts=stereo"


def input_args(plan: EditPlan, src: SourceFacts) -> list[str]:
    args: list[str] = []
    for seg in plan.segments:
        args += ["-ss", f"{max(0.0, seg.start - src.offset):.3f}", "-t", f"{seg.duration:.3f}",
                 "-i", str(src.path)]  # fmt: skip
    return args


def loudnorm_measure_filter(plan: EditPlan) -> str:
    a = plan.audio
    return f"loudnorm=I={a.target_lufs:g}:TP={a.true_peak_db:g}:LRA={a.lra:g}:print_format=json"


def loudnorm_apply_filter(plan: EditPlan, measured: dict[str, str] | None) -> str:
    """Second-pass loudnorm.

    With first-pass measurements loudnorm applies one linear gain (no pumping); if
    the clip is silent or measuring failed it would amplify noise, so the audio is
    left alone instead.
    """
    if measured is None:
        return "anull"
    a = plan.audio
    return (
        f"loudnorm=I={a.target_lufs:g}:TP={a.true_peak_db:g}:LRA={a.lra:g}"
        f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
        f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
        f":offset={measured['target_offset']}:linear=true,aresample={AUDIO_RATE}"
    )


def parse_loudnorm(stderr: str) -> dict[str, str] | None:
    """The JSON block loudnorm prints at the end of a measuring pass."""
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, flags=re.S)
    if not blocks:
        return None
    data = json.loads(blocks[-1])
    if not all(k in data for k in ("input_i", "input_tp", "input_lra", "input_thresh",
                                   "target_offset")):  # fmt: skip
        return None
    try:
        if float(data["input_i"]) < -70:  # silence (-inf or gated out)
            return None
    except ValueError:
        return None
    return {k: str(v) for k, v in data.items()}


def filter_graph(
    plan: EditPlan,
    src: SourceFacts,
    out: OutputSpec,
    cmd_files: list[Path | None],
    crop_lefts: list[float],
    audio_filter: str,
    *,
    video: bool = True,
    audio: bool = True,
    captions: Path | None = None,
    fonts: Path | None = None,
) -> str:
    """The complete ``-filter_complex`` string. Outputs ``[vout]`` and ``[aout]``.

    With ``video=False`` only the audio graph is built (the loudness-measuring pass);
    with ``audio=False`` only the video graph (single-segment thumbnails).
    ``captions`` is an ASS file in *output* time, burned in after concatenation so
    pages flow across segment joins; ``fonts`` is the bundled font directory.
    """
    chains: list[str] = []
    pads: list[str] = []
    for i, _ in enumerate(plan.segments):
        if video:
            chains.append(segment_video(plan, i, src, out, cmd_files[i], crop_lefts[i]))
            pads.append(f"[v{i}]")
        if audio:
            chains.append(f"[{i}:{src.audio_index}]{audio_chain()}[a{i}]")
            pads.append(f"[a{i}]")
    n = len(plan.segments)
    post = "null"  # no-op, so the output label is always [vout]
    if captions is not None:
        post = f"subtitles=filename={escape_filter_value(str(captions))}"
        if fonts is not None:
            post += f":fontsdir={escape_filter_value(str(fonts))}"
    if not audio:
        if n != 1:
            raise ValueError("a video-only graph takes exactly one segment")
        chains.append(f"[v0]{post}[vout]")
        return ";".join(chains)
    if n == 1:
        acat = "[a0]"
        if video:
            chains.append(f"[v0]{post}[vout]")
    else:
        vcat = "[vcat]" if video else ""
        chains.append(f"{''.join(pads)}concat=n={n}:v={1 if video else 0}:a=1{vcat}[acat]")
        if video:
            chains.append(f"[vcat]{post}[vout]")
        acat = "[acat]"
    chains.append(f"{acat}{audio_filter}[aout]")
    return ";".join(chains)
