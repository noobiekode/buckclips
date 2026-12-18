"""Turn the fused highlight score into short-clip and long-segment candidates."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import numpy.typing as npt

from buckclips.config import DetectSettings
from buckclips.detect.fusion import FloatArray, Fusion, gaussian_smooth
from buckclips.detect.snap import EditPoints, snap
from buckclips.models import Chapter
from buckclips.models.candidates import Candidate, ClipKind, SignalContribution, WhyRecord
from buckclips.models.signals import SignalEvent


def within(cands: list[Candidate], duration: float) -> list[Candidate]:
    """``cands`` kept inside ``[0, duration]``, dropping any left with nothing in it.

    Boundaries are padded after the last word (to let it ring out), which can reach past
    the end of the video or of the part being clipped; the render then has no media
    for it and fails.
    """
    out = []
    for c in cands:
        start, end = max(0.0, c.start), min(c.end, duration)
        if end - start <= 0:
            continue
        if (start, end) != (c.start, c.end):
            c = c.model_copy(update={"start": round(start, 3), "end": round(end, 3)})
        out.append(c)
    return out


def auto_short_count(duration_s: float) -> int:
    """Default number of shorts: about one per 10 minutes, between 4 and 15.

    One to three clips feels thin for a long stream, so we never default below 4.
    """
    return int(min(15, max(4, round(duration_s / 600))))


def auto_long_count(duration_s: float) -> int:
    """About one long cut per 45 minutes, between 1 and 5 (0 if the VOD is too short)."""
    if duration_s < 6 * 60:
        return 0
    return int(min(5, max(1, round(duration_s / 2700))))


def wanted_counts(cfg: DetectSettings, duration_s: float) -> tuple[int, int]:
    """Number of short and long clips to deliver (``"auto"`` resolved by duration)."""
    n_short = auto_short_count(duration_s) if cfg.short.count == "auto" else int(cfg.short.count)
    n_long = auto_long_count(duration_s) if cfg.long.count == "auto" else int(cfg.long.count)
    return n_short, n_long


def pick_peaks(h: FloatArray, min_gap_bins: int, limit: int) -> list[int]:
    """Greedy non-maximum suppression: highest bins first, none closer than ``min_gap``."""
    order = np.argsort(h)[::-1]
    taken: list[int] = []
    blocked = np.zeros(len(h), dtype=bool)
    for i in order:
        if len(taken) >= limit or h[i] <= 0:
            break
        if blocked[i]:
            continue
        taken.append(int(i))
        blocked[max(0, i - min_gap_bins) : i + min_gap_bins + 1] = True
    return taken


def why_at(fusion: Fusion, peak_bin: int) -> WhyRecord:
    """The explanation of a candidate peaking at ``peak_bin``: each signal's share."""
    weighted = {n: fusion.weights[n] * s[peak_bin] for n, s in fusion.strengths.items()}
    total = sum(weighted.values()) or 1.0
    contributions = {
        n: SignalContribution(
            raw=round(float(fusion.raw[n][peak_bin]), 3),
            unit=fusion.units.get(n, ""),
            z=round(float(fusion.z[n][peak_bin]), 2),
            strength=round(float(fusion.strengths[n][peak_bin]), 3),
            weight=fusion.weights[n],
            share=round(float(weighted[n] / total), 3),
        )
        for n in fusion.strengths
    }
    return WhyRecord(
        peak_time=round(peak_bin * fusion.hop_s, 2),
        fused_at_peak=round(float(fusion.fused[peak_bin]), 4),
        agreeing_signals=fusion.agreeing(peak_bin),
        contributions=contributions,
        static_penalty=round(float(fusion.static[peak_bin]), 2)
        if fusion.static is not None
        else 0.0,
        chat_lag_s=fusion.chat_lag_s,
    )


def categories_in(events: Sequence[SignalEvent], start: float, end: float) -> list[str]:
    """Most frequent reaction categories inside the clip (from chat and transcript)."""
    counts: dict[str, float] = {}
    for e in events:
        if start <= e.t <= end and e.label != "cut":
            counts[e.label] = counts.get(e.label, 0.0) + e.value
    return [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:3]


def short_candidates(
    fusion: Fusion,
    cfg: DetectSettings,
    points: EditPoints,
    events: Sequence[SignalEvent],
    duration: float,
    limit: int,
) -> list[Candidate]:
    """Short clips around fused-score peaks.

    For each peak: walk *back* to the last calm moment (build-up matters in gaming:
    the setup before the clutch) and *forward* through the reaction, then enforce
    length limits and snap both ends to edit points.
    """
    h = fusion.fused
    hop = fusion.hop_s
    sc = cfg.short
    peaks = pick_peaks(h, int(sc.min_gap_s / hop), limit)
    out: list[Candidate] = []
    for rank, p in enumerate(peaks):
        calm = sc.calm_fraction * h[p]
        a = p
        while a > 0 and h[a - 1] > calm and (p - a) * hop < sc.pre_roll_max_s:
            a -= 1
        b = p
        while b < len(h) - 1 and h[b + 1] > calm and (b - p) * hop < sc.post_roll_max_s:
            b += 1
        start = max(0.0, min(a * hop, p * hop - sc.pre_roll_min_s))
        end = min(duration, max((b + 1) * hop, p * hop + sc.post_roll_min_s))

        # Too short: grow around the peak, 60 % before / 40 % after.
        if end - start < sc.min_s:
            missing = sc.min_s - (end - start)
            start = max(0.0, start - missing * 0.6)
            end = min(duration, start + sc.min_s)
            start = max(0.0, end - sc.min_s)
        # Too long: keep the max-length window with the most fused score that still
        # contains the peak.
        if end - start > sc.max_s:
            width = int(sc.max_s / hop)
            lo_bin, hi_bin = int(start / hop), int(end / hop)
            best_lo, best_sum = lo_bin, -1.0
            for s0 in range(max(lo_bin, p - width + 1), min(p, hi_bin - width) + 1):
                total = float(h[s0 : s0 + width].sum())
                if total > best_sum:
                    best_lo, best_sum = s0, total
            start, end = best_lo * hop, best_lo * hop + sc.max_s

        start, note_a = snap(start, points, sc.snap_window_s, is_start=True)
        end, note_b = snap(end, points, sc.snap_window_s, is_start=False)
        start, end = max(0.0, start), min(duration, end)
        if end - start < sc.min_s * 0.8:
            continue  # snapping collapsed it (e.g. at the very end of the VOD)

        a_bin, b_bin = int(start / hop), max(int(start / hop) + 1, int(end / hop))
        signal_score = float(0.6 * h[p] + 0.4 * h[a_bin:b_bin].mean())
        why = why_at(fusion, p)
        why.boundary_notes = [note_a, note_b]
        out.append(
            Candidate(
                id=f"s{rank + 1:02d}",
                kind=ClipKind.SHORT,
                start=round(start, 3),
                end=round(end, 3),
                peak=round(p * hop, 2),
                signal_score=round(signal_score, 4),
                score=round(signal_score, 4),
                categories=categories_in(events, start, end),
                why=why,
            )
        )
    return dedupe(out, cfg.short.max_overlap)


def dedupe(cands: list[Candidate], max_overlap: float) -> list[Candidate]:
    """Drop a candidate overlapping a better one by more than ``max_overlap`` of the
    shorter clip's length."""
    kept: list[Candidate] = []
    for c in sorted(cands, key=lambda c: -c.score):
        clash = False
        for k in kept:
            inter = max(0.0, min(c.end, k.end) - max(c.start, k.start))
            if inter > max_overlap * min(c.duration, k.duration):
                clash = True
                break
        if not clash:
            kept.append(c)
    return kept


def _runs(mask: npt.NDArray[np.bool_], min_len: int) -> list[tuple[int, int]]:
    """``[start, end)`` index runs where ``mask`` is true for ≥ ``min_len`` bins."""
    runs, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]:
                j += 1
            if j - i >= min_len:
                runs.append((i, j))
            i = j
        else:
            i += 1
    return runs


def long_candidates(
    fusion: Fusion,
    cfg: DetectSettings,
    points: EditPoints,
    events: Sequence[SignalEvent],
    chapters: list[Chapter],
    duration: float,
    limit: int,
) -> list[Candidate]:
    """Coherent 5-10 minute segments (a match, a round, a boss fight).

    1. Hard boundaries: chapter changes (Twitch game switches) and stretches of
       static screen (menus, lobby, loading, BRB) — a match rarely spans either.
    2. The spans between boundaries are "episodes". Episodes longer than the max are
       split at their quietest moment (score smoothed over 30 s) until they fit.
    3. Each piece is scored on intensity (mean of its top 20 % of bins), arc (the
       peak lands in the second half: rising action) and coverage (share of time
       something is happening). Pieces shorter than the min are dropped.
    """
    if limit <= 0:
        return []
    h = fusion.fused
    hop = fusion.hop_s
    lc = cfg.long
    n = len(h)
    blocked = np.zeros(n, dtype=bool)
    if fusion.static is not None:
        for a, b in _runs(fusion.static > 0.5, int(lc.static_boundary_s / hop)):
            blocked[a:b] = True
    cut_bins = {min(n - 1, int(c.start / hop)) for c in chapters if c.start > 0}

    episodes: list[tuple[int, int]] = []
    start: int | None = None
    for i in range(n + 1):
        boundary = i == n or blocked[i] or i in cut_bins
        if boundary and start is not None:
            episodes.append((start, i))
            start = None
        if i < n and not blocked[i] and start is None:
            start = i
    smooth = gaussian_smooth(h, 30 / hop)
    max_bins, min_bins = int(lc.max_s / hop), int(lc.min_s / hop)

    def split(a: int, b: int) -> list[tuple[int, int]]:
        if b - a <= max_bins:
            return [(a, b)]
        lo, hi = a + min_bins, b - min_bins
        mid = (a + b) // 2 if hi <= lo else lo + int(np.argmin(smooth[lo:hi]))
        return split(a, mid) + split(mid, b)

    pieces = [p for a, b in episodes for p in split(a, b) if p[1] - p[0] >= min_bins]
    calm = float(np.percentile(h, 50)) if n else 0.0
    out: list[Candidate] = []
    for a, b in pieces:
        seg = h[a:b]
        top = np.sort(seg)[-max(1, len(seg) // 5) :]
        intensity = float(top.mean())
        peak = a + int(np.argmax(seg))
        # Arc: a peak in the second half means rising action with a payoff, which
        # watches better than a segment that peaks early and fizzles out.
        arc = 1.0 if (peak - a) / (b - a) >= 0.5 else 0.5
        coverage = float(np.mean(seg > calm))
        score = intensity * (0.6 + 0.2 * arc + 0.2 * coverage)
        s, note_a = snap(a * hop, points, 5.0, is_start=True)
        e, note_b = snap(min(duration, b * hop), points, 5.0, is_start=False)
        why = why_at(fusion, peak)
        shape = f"intensity {intensity:.3f}, arc {arc:.1f}, coverage {coverage:.2f}"
        why.boundary_notes = [note_a, note_b, shape]
        out.append(
            Candidate(
                id="",
                kind=ClipKind.LONG,
                start=round(max(0.0, s), 3),
                end=round(min(duration, e), 3),
                peak=round(peak * hop, 2),
                signal_score=round(score, 4),
                score=round(score, 4),
                categories=categories_in(events, a * hop, b * hop),
                why=why,
            )
        )
    out = dedupe(out, 0.1)[:limit]
    for i, c in enumerate(out):
        c.id = f"l{i + 1:02d}"
    return out
