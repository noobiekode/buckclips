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
from buckclips.models import ClipFormat, CropKey, EditPlan, TimeRange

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


def crop_size(fmt: ClipFormat, src: SourceFacts) -> tuple[int, int]:
    """Full-height crop window of the output aspect, in source pixels."""
    aw, ah = fmt.aspect
    return min(src.width, _even(src.height * aw / ah)), src.height


def x_at(track: list[CropKey], t: float) -> float:
    """Crop centre (0..1) at source time ``t``: linear between keys, held outside."""
    if t <= track[0].t:
        return track[0].x
    for a, b in itertools.pairwise(track):
        if t <= b.t:
            return a.x + (b.x - a.x) * (t - a.t) / (b.t - a.t) if b.t > a.t else b.x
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
    points = [seg.start, *[k.t for k in track if seg.start < k.t < seg.end], seg.end]
    lefts = [_left_px(x_at(track, t), src_w, crop_w) for t in points]
    initial = lefts[0]
    if max(lefts) - min(lefts) < 0.5:
        return initial, None
    lines = []
    for j in range(len(points) - 1):
        ta, tb, xa, xb = points[j], points[j + 1], lefts[j], lefts[j + 1]
        rel_a, dur = ta - seg.start, tb - ta
        if dur <= 0:
            continue
        if abs(xb - xa) < 0.5:
            expr = f"{xa:.2f}"
        else:
            # No commas or semicolons allowed: they separate sendcmd commands/intervals.
            expr = f"{xa:.2f}+({xb - xa:.2f})*(t-{rel_a:.3f})/{dur:.3f}"
        lines.append(f"{rel_a:.3f} {target} x {expr};")
    return initial, "\n".join(lines) + "\n"


def video_chain(
    plan: EditPlan,
    seg_index: int,
    src: SourceFacts,
    out: OutputSpec,
    cmd_file: Path | None,
    crop_left: float,
) -> str:
    """Filters for one segment's video, from re-timing to the final pixel format."""
    parts = ["setpts=PTS-STARTPTS"]
    if plan.layout.kind == "crop":
        cw, ch = crop_size(plan.format, src)
        if cmd_file is not None:
            parts.append(f"sendcmd=f={escape_filter_value(str(cmd_file))}")
        # Named instance so sendcmd can address this segment's crop.
        parts.append(f"crop@c{seg_index}=w={cw}:h={ch}:x={crop_left:.2f}:y=0")
        parts.append(f"scale={out.width}:{out.height}:flags=lanczos")
    else:
        # Letterbox: scale to fit inside the output, then pad to the exact size.
        parts.append(
            f"scale={out.width}:{out.height}:force_original_aspect_ratio=decrease:flags=lanczos"
        )
        parts.append(f"pad={out.width}:{out.height}:(ow-iw)/2:(oh-ih)/2:color=black")
    # Square pixels and one constant frame rate per segment, so concat accepts them
    # and phones don't stutter on variable-frame-rate OBS captures.
    parts += ["setsar=1", f"fps={out.fps:g}", "format=yuv420p"]
    return ",".join(parts)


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
    captions: Path | None = None,
    fonts: Path | None = None,
) -> str:
    """The complete ``-filter_complex`` string. Outputs ``[vout]`` and ``[aout]``.

    With ``video=False`` only the audio graph is built (the loudness-measuring pass).
    ``captions`` is an ASS file in *output* time, burned in after concatenation so
    pages flow across segment joins; ``fonts`` is the bundled font directory.
    """
    chains: list[str] = []
    pads: list[str] = []
    for i, _ in enumerate(plan.segments):
        if video:
            chains.append(
                f"[{i}:{src.video_index}]"
                f"{video_chain(plan, i, src, out, cmd_files[i], crop_lefts[i])}[v{i}]"
            )
            pads.append(f"[v{i}]")
        chains.append(f"[{i}:{src.audio_index}]{audio_chain()}[a{i}]")
        pads.append(f"[a{i}]")
    n = len(plan.segments)
    post = "null"  # no-op, so the output label is always [vout]
    if captions is not None:
        post = f"subtitles=filename={escape_filter_value(str(captions))}"
        if fonts is not None:
            post += f":fontsdir={escape_filter_value(str(fonts))}"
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
