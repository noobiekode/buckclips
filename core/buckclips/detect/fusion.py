"""Normalise signals against the stream's own baseline and fuse them into one score.

The maths, in order (all per 0.5 s bin):

1. **Robust z-score** against a rolling baseline:
   ``z = (x - rolling_median) / (1.4826 * rolling_MAD)``. Median/MAD instead of
   mean/std so the highlights themselves don't inflate the baseline, and rolling
   (10 min) so a quiet lobby and a loud match are each judged against themselves.
2. **Strength** ``s = clip(z, 0, cap) / cap``: only *above-normal* moments count,
   and one extreme outlier can't dominate (cap = 6 robust deviations).
3. **Chat lag**: chat reacts several seconds after the event (stream delay + typing),
   so chat series are shifted earlier by a lag estimated per VOD.
4. **Weighted mean** over *available* signals, so a VOD without chat isn't
   penalised: weights renormalise over what exists.
5. **Agreement bonus**: if ≥2 independent signals are strong (s > 0.5) at once,
   multiply by ``1 + β·(count−1)``. Real highlights move several signals; a loud
   ad or a dog barking moves one.
6. **Static penalty**: multiply by ``1 − w·static`` (menus, BRB, loading), except
   where someone is talking (a still talking head is not a BRB screen).
7. **Gaussian smoothing** (σ = 2 s) so peaks reflect moments, not single bins.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from buckclips.config import DetectSettings
from buckclips.models.signals import SignalSeries

FloatArray = npt.NDArray[np.float64]

CHAT_SIGNALS = ("chat.velocity", "chat.hype")
STATIC_SIGNAL = "video.static"
VOICE_SIGNAL = "audio.voice"
# Speech this close to a still frame still counts: pauses between sentences.
_SPEECH_SLACK_S = 5.0
_MAD_SCALE = 1.4826  # makes MAD comparable to a standard deviation for normal data
# A gated signal's local baseline needs this many active bins in its window (20 bins
# = 10 s of speech at the default hop); sparser windows borrow from their neighbours.
_MIN_ACTIVE = 20


def rolling_baseline(
    x: FloatArray,
    window: int,
    step: int | None = None,
    mask: npt.NDArray[np.bool_] | None = None,
) -> tuple[FloatArray, FloatArray]:
    """Rolling median and MAD, computed on a coarse grid and interpolated.

    Exact per-bin rolling medians on a 6 h VOD (43 200 bins × 1 200-bin window)
    would need ~400 MB; sampling the baseline every ``step`` bins is visually and
    numerically indistinguishable because baselines change slowly.

    With ``mask``, only masked-in bins form the baseline. Grid points whose window
    holds fewer than ``_MIN_ACTIVE`` of them are interpolated from their neighbours
    (or take the global masked baseline if there are none).
    """
    n = len(x)
    if n == 0:
        return np.zeros(0), np.zeros(0)
    step = step or max(1, window // 20)
    half = window // 2
    centres = np.arange(0, n, step)
    med = np.full(len(centres), np.nan)
    mad = np.full(len(centres), np.nan)
    for i, c in enumerate(centres):
        lo, hi = max(0, c - half), min(n, c + half + 1)
        w = x[lo:hi] if mask is None else x[lo:hi][mask[lo:hi]]
        if len(w) < (1 if mask is None else _MIN_ACTIVE):
            continue
        m = np.median(w)
        med[i] = m
        mad[i] = np.median(np.abs(w - m))
    ok = ~np.isnan(med)
    if not ok.any():
        pool = x if mask is None or not mask.any() else x[mask]
        centre = float(np.median(pool))
        return np.full(n, centre), np.full(n, float(np.median(np.abs(pool - centre))))
    grid = np.arange(n)
    return np.interp(grid, centres[ok], med[ok]), np.interp(grid, centres[ok], mad[ok])


def robust_z(
    x: FloatArray, window_bins: int, mask: npt.NDArray[np.bool_] | None = None
) -> FloatArray:
    """Rolling robust z-score with a scale floor.

    A sparse signal (e.g. chat in a small channel) has MAD = 0 almost everywhere,
    which would turn a single message into z = ∞. The floor uses the *global*
    spread so one message can never look like an explosion.

    With ``mask`` (a gated signal's active bins), the baseline and spread come from
    active bins only, and inactive bins get z = 0 (neutral).
    """
    med, mad = rolling_baseline(x, window_bins, mask=mask)
    pool = x if mask is None or not mask.any() else x[mask]
    global_mad = float(np.median(np.abs(pool - np.median(pool)))) if len(pool) else 0.0
    global_spread = global_mad if global_mad > 0 else float(np.std(pool)) if len(pool) else 0.0
    floor = max(0.5 * _MAD_SCALE * global_spread, 1e-6)
    scale = np.maximum(_MAD_SCALE * mad, floor)
    result: FloatArray = (x - med) / scale
    if mask is not None:
        result = np.where(mask, result, 0.0)
    return result


def speech_lifts_static(
    static: FloatArray, voice: SignalSeries | None, n_bins: int, hop_s: float
) -> FloatArray:
    """The static-screen penalty with talking stretches taken out.

    A still frame while someone talks is a talking head (a podcast, a "just
    chatting" camera), not a menu or a BRB screen. Without this, a podcast on a
    dark set counted as static for most of its length: it got no long cuts and its
    shorts were scored down.
    """
    if voice is None or not voice.available:
        return static
    speech = active_mask(voice, n_bins)
    if speech is None or not speech.any():
        return static
    k = max(1, round(_SPEECH_SLACK_S / hop_s))
    near = np.convolve(speech.astype(np.float64), np.ones(2 * k + 1), mode="same") > 0
    out: FloatArray = np.where(near[: static.size], 0.0, static)
    return out


def active_mask(s: SignalSeries, n_bins: int) -> npt.NDArray[np.bool_] | None:
    """Bins inside a gated signal's ``active`` ranges, or ``None`` if it isn't gated."""
    if s.active is None:
        return None
    mask = np.zeros(n_bins, dtype=bool)
    for start, end in s.active:
        mask[int(start / s.hop_s) : int(np.ceil(end / s.hop_s))] = True
    return mask


def strength(z: FloatArray, cap: float) -> FloatArray:
    result: FloatArray = np.clip(z, 0.0, cap) / cap
    return result


def gaussian_smooth(x: FloatArray, sigma_bins: float) -> FloatArray:
    if sigma_bins <= 0 or len(x) == 0:
        return x
    radius = int(np.ceil(3 * sigma_bins))
    k = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma_bins) ** 2)
    k /= k.sum()
    padded = np.pad(x, radius, mode="edge")
    result: FloatArray = np.convolve(padded, k, mode="valid")
    return result


def shift_earlier(x: FloatArray, bins: int) -> FloatArray:
    """Move a series ``bins`` earlier in time (pad the tail with its last value)."""
    if bins <= 0:
        return x
    if bins >= len(x):
        return np.full_like(x, x[-1] if len(x) else 0.0)
    result: FloatArray = np.concatenate([x[bins:], np.full(bins, x[-1])])
    return result


def estimate_chat_lag(
    chat: FloatArray, reference: FloatArray, hop_s: float, cfg: DetectSettings
) -> tuple[float, str]:
    """Estimate how many seconds chat trails the action.

    Cross-correlate (normalised) chat activity with the non-chat excitement over
    lags ``chat_lag_min_s..chat_lag_max_s``, chat *later* than the reference. If the
    correlation peak is weak or the signals are too short, fall back to the default.

    Returns:
        ``(lag seconds, explanation)``.
    """
    lo, hi = int(cfg.chat_lag_min_s / hop_s), int(cfg.chat_lag_max_s / hop_s)
    if len(chat) < hi * 4 or not chat.any() or not reference.any():
        return cfg.chat_lag_default_s, "default (too little data to estimate)"

    def onsets(x: FloatArray) -> FloatArray:
        # Correlate *rises*, not levels: a 2 s explosion and a 10 s chat flood only
        # line up unambiguously at their starts; correlating the levels gives a flat
        # plateau of equally good lags.
        rise = np.clip(np.diff(gaussian_smooth(x, 1.0 / hop_s), prepend=x[0]), 0, None)
        result: FloatArray = (rise - rise.mean()) / (rise.std() + 1e-9)
        return result

    a, b = onsets(reference), onsets(chat)
    best_lag, best_corr = lo, -1.0
    for lag in range(lo, hi + 1):
        corr = float(np.mean(a[: len(a) - lag] * b[lag:]))
        if corr > best_corr:
            best_lag, best_corr = lag, corr
    if best_corr < cfg.chat_lag_min_correlation:
        return cfg.chat_lag_default_s, f"default (weak correlation {best_corr:.2f})"
    return best_lag * hop_s, f"estimated (correlation {best_corr:.2f})"


@dataclass
class Fusion:
    """Result of fusing all signals."""

    hop_s: float
    weights: dict[str, float]
    z: dict[str, FloatArray] = field(default_factory=dict)
    strengths: dict[str, FloatArray] = field(default_factory=dict)
    raw: dict[str, FloatArray] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    static: FloatArray | None = None
    fused: FloatArray = field(default_factory=lambda: np.zeros(0))
    unsmoothed: FloatArray = field(default_factory=lambda: np.zeros(0))
    chat_lag_s: float | None = None
    chat_lag_note: str | None = None

    def agreeing(self, i: int) -> list[str]:
        return [n for n, s in self.strengths.items() if s[i] > 0.5]


def fuse(series: dict[str, SignalSeries], cfg: DetectSettings, n_bins: int, hop_s: float) -> Fusion:
    """Fuse available signals into one highlight score (see module docstring)."""
    weights = {n: w for n, w in cfg.effective_weights().items() if w > 0}
    usable = {n: s for n, s in series.items() if s.available and n in weights and not s.penalty}
    window = max(3, int(cfg.baseline_window_s / hop_s))

    def as_array(s: SignalSeries) -> FloatArray:
        arr = np.zeros(n_bins)
        vals = np.asarray(s.values[:n_bins], dtype=np.float64)
        arr[: len(vals)] = vals
        return arr

    result = Fusion(hop_s=hop_s, weights={n: weights[n] for n in usable})
    for name, s in usable.items():
        raw = as_array(s)
        z = robust_z(raw, window, active_mask(s, n_bins))
        result.raw[name], result.z[name], result.units[name] = raw, z, s.unit
        result.strengths[name] = strength(z, cfg.z_cap)

    chat_names = [n for n in CHAT_SIGNALS if n in result.strengths]
    if chat_names:
        others = [result.strengths[n] for n in result.strengths if n not in CHAT_SIGNALS]
        reference = np.mean(others, axis=0) if others else np.zeros(n_bins)
        chat_activity = np.mean([result.strengths[n] for n in chat_names], axis=0)
        if cfg.chat_lag_s == "auto":
            lag, note = estimate_chat_lag(chat_activity, reference, hop_s, cfg)
        else:
            lag, note = float(cfg.chat_lag_s), "configured"
        shift = round(lag / hop_s)
        for n in chat_names:
            result.strengths[n] = shift_earlier(result.strengths[n], shift)
            result.z[n] = shift_earlier(result.z[n], shift)
            result.raw[n] = shift_earlier(result.raw[n], shift)
        result.chat_lag_s, result.chat_lag_note = lag, note

    if not result.strengths:
        result.fused = result.unsmoothed = np.zeros(n_bins)
        return result

    total_w = sum(result.weights.values())
    excite = sum(result.weights[n] * s for n, s in result.strengths.items()) / total_w
    count = np.sum([s > 0.5 for s in result.strengths.values()], axis=0)
    agree = np.where(count >= 2, 1 + cfg.agreement_bonus * (count - 1), 1.0)
    score = excite * agree
    static = series.get(STATIC_SIGNAL)
    if static is not None and static.available and cfg.static_penalty > 0:
        result.static = speech_lifts_static(as_array(static), series.get(VOICE_SIGNAL),
                                            n_bins, hop_s)  # fmt: skip
        score = score * (1 - cfg.static_penalty * np.clip(result.static, 0, 1))
    result.unsmoothed = score
    result.fused = gaussian_smooth(score, cfg.smooth_sigma_s / hop_s)
    return result
