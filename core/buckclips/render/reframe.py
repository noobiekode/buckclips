"""Where a 9:16 window should sit inside a 16:9 frame over time (ADR 0023).

The "motion" tracker looks at the analysis proxy, finds the horizontal centre of
frame-to-frame change, and turns that noisy target into a calm camera path:

1. **Target:** per frame, the weighted *median* column of absolute frame difference.
   The median (not the mean) keeps one moving HUD element from dragging the window
   away from where most of the action is. Near-still frames give no target.
2. **Smoothing:** a ~2 s rolling median removes flicker and single-frame spikes.
3. **Camera:** holds still while the target stays inside a dead zone, then pans at a
   capped speed until it is centred again. It only commits to a pan once the target
   has stayed outside the dead zone for a second, so a brief flurry elsewhere doesn't
   cause an out-and-back wiggle. Hysteresis (start panning far off-centre, stop when
   nearly centred) avoids constant micro-corrections, which look amateur.
4. **Keys:** the per-frame path is simplified (Ramer-Douglas-Peucker) to a few
   change points. The renderer pans linearly between them, so only change points
   reach FFmpeg (``sendcmd``), never per-frame values.

Following the speaker instead (podcasts, interviews) is ``speakers.py`` (ADR 0037).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from buckclips.media import FFmpegTools
from buckclips.models import Box, CropKey

FloatArray = NDArray[np.float64]

TRACK_FPS = 4.0
TRACK_WIDTH = 160
# A frame says nothing about where the action is when even its most-changed column
# moved less than this (mean grey levels of 255). Compression noise on a still
# screen sits around 0.2-0.5. The *strongest* column is used, not the frame mean:
# a small moving object barely changes the whole-frame mean.
_STILL_LEVEL = 3.0
_SMOOTH_S = 2.0
_SETTLE = 0.02  # stop panning when this close to the target (fraction of width)
_COMMIT_S = 1.0  # the target must stay outside the dead zone this long to start a pan
_SIMPLIFY_EPS = 0.004  # max deviation of the simplified path (fraction of width)


def crop_fraction(src_w: int, src_h: int, aspect: tuple[int, int]) -> float:
    """Width of a full-height ``aspect`` window as a fraction of the source width."""
    aw, ah = aspect
    return (src_h * aw / ah) / src_w


def decode_motion_columns(
    tools: FFmpegTools,
    proxy: Path,
    start: float,
    end: float,
    src_w: int,
    src_h: int,
    exclude: Box | None = None,
) -> tuple[FloatArray, FloatArray]:
    """Decode ``[start, end)`` of the proxy as small grey frames.

    Returns:
        ``(times, columns)``: source times of each frame difference and a
        ``(frames, TRACK_WIDTH)`` array of mean absolute difference per column.
    """
    w = TRACK_WIDTH
    h = max(2, round(w * src_h / src_w / 2) * 2)
    cmd = [
        str(tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error",
        # input seeking: fast on long proxies, and frame-accurate when transcoding
        "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(proxy),
        "-vf", f"fps={TRACK_FPS:g},scale={w}:{h}:flags=area,format=gray",
        "-f", "rawvideo", "pipe:1",
    ]  # fmt: skip
    proc = subprocess.run(cmd, capture_output=True, check=False)
    data = np.frombuffer(proc.stdout, dtype=np.uint8)
    n = len(data) // (w * h)
    if n < 2:
        return np.zeros(0), np.zeros((0, w))
    frames = data[: n * w * h].reshape(n, h, w).astype(np.float64)
    diff = np.abs(np.diff(frames, axis=0))
    if exclude is not None:
        # The facecam moves (the streamer talks, gestures) but isn't the action; left
        # in, it pulls the gameplay crop towards the corner it sits in.
        x, y, bw, bh = exclude.to_pixels(w, h)
        diff[:, y : y + bh, x : x + bw] = 0.0
    columns: FloatArray = diff.mean(axis=1)
    times: FloatArray = start + np.arange(1, n) / TRACK_FPS
    return times, columns


def motion_targets(columns: FloatArray) -> FloatArray:
    """Per-frame horizontal centre of motion (0..1), NaN where nothing moves."""
    n, w = columns.shape if columns.size else (0, TRACK_WIDTH)
    out = np.full(n, np.nan)
    xs = (np.arange(w) + 0.5) / w
    for i in range(n):
        col = columns[i]
        if col.max() < _STILL_LEVEL:
            continue
        # Subtract the frame's typical column so evenly spread change (camera pans,
        # grain) doesn't count; what's left is where *more* is happening.
        energy = np.clip(col - np.median(col), 0, None)
        total = energy.sum()
        if total <= 0:
            out[i] = 0.5  # uniform motion everywhere: no reason to move off-centre
            continue
        cdf = np.cumsum(energy) / total
        out[i] = float(xs[int(np.searchsorted(cdf, 0.5))])
    return out


def _fill_and_smooth(targets: FloatArray, fps: float) -> FloatArray:
    if targets.size == 0 or np.all(np.isnan(targets)):
        return np.full(targets.size, 0.5)
    filled = targets.copy()
    # Hold the last known target through still stretches; back-fill the start.
    for i in range(1, filled.size):
        if np.isnan(filled[i]):
            filled[i] = filled[i - 1]
    first = int(np.argmax(~np.isnan(filled)))
    filled[:first] = filled[first]
    half = max(1, int(_SMOOTH_S * fps / 2))
    padded = np.pad(filled, half, mode="edge")
    smoothed: FloatArray = np.array(
        [np.median(padded[i : i + 2 * half + 1]) for i in range(filled.size)]
    )
    return smoothed


def camera_path(
    targets: FloatArray, fps: float, half_width: float, dead_zone: float, max_speed: float
) -> FloatArray:
    """Turn smoothed targets into a calm camera centre per frame.

    Args:
        targets: Smoothed target centres (0..1).
        fps: Frames per second of ``targets``.
        half_width: Half the crop window width (fraction of source width); the
            centre is clamped to ``[half_width, 1 - half_width]``.
        dead_zone: Start panning when the target is further than this.
        max_speed: Maximum pan speed in widths per second.
    """
    lo, hi = half_width, 1.0 - half_width
    goal = np.clip(targets, lo, hi)
    if goal.size == 0:
        return goal
    step = max_speed / fps
    commit_frames = max(1, round(_COMMIT_S * fps))
    cam = np.empty_like(goal)
    cam[0] = float(np.median(goal[: max(1, int(fps * _SMOOTH_S))]))
    panning = False
    outside = 0  # consecutive frames the target has been outside the dead zone
    for i in range(1, goal.size):
        err = goal[i] - cam[i - 1]
        outside = outside + 1 if abs(err) > dead_zone else 0
        if not panning and outside >= commit_frames:
            panning = True
        if panning:
            move = float(np.clip(err, -step, step))
            cam[i] = cam[i - 1] + move
            if abs(goal[i] - cam[i]) < _SETTLE:
                panning = False
        else:
            cam[i] = cam[i - 1]
    result: FloatArray = np.clip(cam, lo, hi)
    return result


def simplify(times: FloatArray, values: FloatArray, eps: float = _SIMPLIFY_EPS) -> list[int]:
    """Indices of a Ramer-Douglas-Peucker simplification of a 1-D path."""
    n = times.size
    if n <= 2:
        return list(range(n))
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        ta, tb, va, vb = times[a], times[b], values[a], values[b]
        seg = np.arange(a + 1, b)
        interp = va + (vb - va) * (times[seg] - ta) / (tb - ta)
        dev = np.abs(values[seg] - interp)
        k = int(np.argmax(dev))
        if dev[k] > eps:
            mid = a + 1 + k
            keep[mid] = True
            stack += [(a, mid), (mid, b)]
    return [int(i) for i in np.flatnonzero(keep)]


def track_from_columns(
    times: FloatArray,
    columns: FloatArray,
    *,
    half_width: float,
    dead_zone: float,
    max_speed: float,
    fallback_t: float,
) -> list[CropKey]:
    """Crop keys for one source range from decoded motion columns."""
    if times.size == 0:
        return [CropKey(t=fallback_t, x=0.5)]
    smoothed = _fill_and_smooth(motion_targets(columns), TRACK_FPS)
    path = camera_path(smoothed, TRACK_FPS, half_width, dead_zone, max_speed)
    keys = [CropKey(t=round(float(times[i]), 3), x=round(float(path[i]), 4))
            for i in simplify(times, path)]  # fmt: skip
    # Collapse a path that never moved to a single key: the renderer then needs no
    # sendcmd at all for this clip.
    if all(abs(k.x - keys[0].x) < 1e-4 for k in keys):
        return [keys[0]]
    return keys


def motion_track(
    tools: FFmpegTools,
    proxy: Path,
    start: float,
    end: float,
    src_w: int,
    src_h: int,
    *,
    half_width: float,
    dead_zone: float,
    max_speed: float,
    exclude: Box | None = None,
) -> list[CropKey]:
    """Crop keys following the action in ``[start, end)`` of the proxy.

    ``exclude`` (e.g. the facecam) is ignored when looking for motion.
    """
    times, columns = decode_motion_columns(tools, proxy, start, end, src_w, src_h, exclude)
    return track_from_columns(
        times,
        columns,
        half_width=half_width,
        dead_zone=dead_zone,
        max_speed=max_speed,
        fallback_t=start,
    )
