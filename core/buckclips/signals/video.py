"""Video signals from one low-resolution decode of the analysis proxy.

``video.motion``: mean absolute difference between consecutive frames. Gameplay
action, camera whips and explosions are high; menus and talking are low.

``video.cuts``: density of hard scene changes (deaths, respawns, replays and
kill-cams often cut).

``video.static``: a *penalty* for menus, loading/BRB screens and AFK: long stretches
with almost no motion, or near-black frames.
"""

from __future__ import annotations

import subprocess

import numpy as np

from buckclips.media import find_tools
from buckclips.models.signals import SignalEvent, SignalSeries
from buckclips.signals.base import FloatArray, SignalInputs, series, unavailable

ANALYSIS_FPS = 4.0
ANALYSIS_WIDTH = 160
_HIST_BINS = 32
# A frame-to-frame mean difference below this many grey levels (of 255) is "nothing
# is moving". Compression noise alone sits around 0.2-0.5 on static screens.
_STILL_LEVEL = 1.0
_STATIC_WINDOW_S = 10.0
_CUT_DENSITY_WINDOW_S = 5.0


def _decode_gray(inputs: SignalInputs) -> tuple[list[float], list[float], list[float], float]:
    """Stream the proxy as small greyscale frames.

    Returns:
        Per-frame ``(motion, histogram distance, mean brightness)`` and the frame
        interval in seconds.
    """
    media = inputs.media
    assert media.proxy is not None and media.proxy_media is not None
    video = media.proxy_media.video
    assert video is not None
    w = ANALYSIS_WIDTH
    # even height that keeps the aspect ratio (yuv/gray scalers need even sizes)
    h = max(2, round(w * video.height / video.width / 2) * 2)
    tools = find_tools(inputs.settings.paths.ffmpeg, inputs.settings.paths.ffprobe)
    cmd = [
        str(tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-i", str(inputs.workspace.path(media.proxy)),
        # fps first (drop frames before scaling = less work), then shrink to gray
        "-vf", f"fps={ANALYSIS_FPS:g},scale={w}:{h}:flags=area,format=gray",
        "-f", "rawvideo", "pipe:1",
    ]  # fmt: skip
    frame_size = w * h
    motion: list[float] = []
    hist_dist: list[float] = []
    brightness: list[float] = []
    prev: FloatArray | None = None
    prev_hist: FloatArray | None = None
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(frame_size)
            if len(buf) < frame_size:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).astype(np.float64)
            hist = np.bincount((frame // (256 / _HIST_BINS)).astype(np.int64),
                               minlength=_HIST_BINS) / frame_size  # fmt: skip
            motion.append(0.0 if prev is None else float(np.abs(frame - prev).mean()))
            # L1 distance of grey histograms (0..2): large only when the whole
            # picture changes, which separates cuts from fast in-game motion.
            hist_dist.append(0.0 if prev_hist is None else float(np.abs(hist - prev_hist).sum()))
            brightness.append(float(frame.mean()))
            prev, prev_hist = frame, hist
        stderr = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
    if proc.returncode not in (0, None) and not motion:
        raise RuntimeError(f"ffmpeg failed decoding proxy: {stderr.strip()[-500:]}")
    return motion, hist_dist, brightness, 1.0 / ANALYSIS_FPS


def _to_bins(per_frame: FloatArray, dt: float, hop_s: float, n_bins: int, how: str) -> FloatArray:
    idx = np.minimum((np.arange(len(per_frame)) * dt / hop_s).astype(np.int64), n_bins - 1)
    if how == "max":
        out = np.zeros(n_bins)
        np.maximum.at(out, idx, per_frame)
        return out
    counts = np.bincount(idx, minlength=n_bins).astype(np.float64)
    sums = np.bincount(idx, weights=per_frame, minlength=n_bins)
    filled = np.divide(sums, counts, out=np.full(n_bins, np.nan), where=counts > 0)
    # bins without a frame (hop shorter than frame interval) take the previous value
    for i in range(1, n_bins):
        if np.isnan(filled[i]):
            filled[i] = filled[i - 1]
    result: FloatArray = np.nan_to_num(filled)
    return result


def detect_cuts(hist_dist: FloatArray, motion: FloatArray) -> FloatArray:
    """Boolean per frame: a hard cut happened between this frame and the previous.

    The threshold adapts to the stream (median + 6 robust deviations) but never goes
    below 0.5, so constant HUD flicker or noisy encodes don't become "cuts".
    """
    if len(hist_dist) < 3:
        return np.zeros(len(hist_dist), dtype=bool)
    med = np.median(hist_dist)
    mad = np.median(np.abs(hist_dist - med)) * 1.4826
    threshold = max(0.5, med + 6 * mad)
    motion_floor = np.median(motion) + 2 * (np.median(np.abs(motion - np.median(motion))) + 1)
    result: FloatArray = (hist_dist > threshold) & (motion > motion_floor)
    return result


class VideoSignals:
    names: tuple[str, ...] = ("video.motion", "video.cuts", "video.static")

    def compute(self, inputs: SignalInputs) -> list[SignalSeries]:
        hop_s = inputs.hop_s
        media = inputs.media
        if media.proxy is None or media.proxy_media is None or media.proxy_media.video is None:
            return [unavailable(n, hop_s, "no video (audio-only source)") for n in self.names]
        motion_l, hist_l, bright_l, dt = _decode_gray(inputs)
        if len(motion_l) < 2:
            return [unavailable(n, hop_s, "video too short to analyse") for n in self.names]
        motion = np.asarray(motion_l)
        hist_dist = np.asarray(hist_l)
        bright = np.asarray(bright_l)
        n_bins = inputs.n_bins

        motion_bins = _to_bins(motion, dt, hop_s, n_bins, "mean")

        cuts = detect_cuts(hist_dist, motion)
        cut_times = np.nonzero(cuts)[0] * dt
        events = [SignalEvent(t=round(float(t), 2), label="cut") for t in cut_times]
        cut_bins = _to_bins(cuts.astype(np.float64), dt, hop_s, n_bins, "max")
        k = max(1, round(_CUT_DENSITY_WINDOW_S / hop_s))
        density = np.convolve(cut_bins, np.ones(k), mode="same")  # cuts per window

        # Static: the centred rolling mean of motion stays below the stillness level,
        # or the frame is near-black (fade/loading/offline).
        w = max(1, round(_STATIC_WINDOW_S / hop_s))
        rolling = np.convolve(motion_bins, np.ones(w) / w, mode="same")
        dark = _to_bins((bright < 16).astype(np.float64), dt, hop_s, n_bins, "mean") > 0.5
        static = ((rolling < _STILL_LEVEL) | dark).astype(np.float64)

        return [
            series("video.motion", motion_bins, hop_s, unit="grey levels"),
            series(
                "video.cuts", density, hop_s, unit=f"cuts/{_CUT_DENSITY_WINDOW_S:g}s", events=events
            ),
            series("video.static", static, hop_s, unit="0/1", penalty=True),
        ]
