"""Snap clip boundaries to natural edit points.

A clip that starts mid-word or ends one frame before the punchline feels broken.
Boundaries move (within a small window) to the best nearby edit point, in priority:

1. **scene cut**: the picture already changes there, so the edit is invisible;
2. **pause**: a gap of ≥0.3 s between words;
3. **sentence edge**: a transcript segment start (for clip starts) or end (for ends).

Finally a boundary that still lands *inside* a word is pushed outside it.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

from buckclips.models import Transcript

MIN_PAUSE_S = 0.3
START_LEAD_S = 0.1  # breathe in before the first word
END_TAIL_S = 0.3  # let the last word ring out


@dataclass(frozen=True)
class EditPoints:
    cuts: list[float]
    pauses: list[float]  # midpoints of gaps between words
    sentence_starts: list[float]
    sentence_ends: list[float]
    words: list[tuple[float, float]]

    @classmethod
    def build(cls, transcript: Transcript | None, cuts: list[float]) -> EditPoints:
        words = [(w.start, w.end) for w in transcript.words()] if transcript else []
        pauses = [
            (a_end + b_start) / 2
            for (_, a_end), (b_start, _) in itertools.pairwise(words)
            if b_start - a_end >= MIN_PAUSE_S
        ]
        segs = transcript.segments if transcript else []
        return cls(
            cuts=sorted(cuts),
            pauses=pauses,
            sentence_starts=[max(0.0, s.start - START_LEAD_S) for s in segs],
            sentence_ends=[s.end + END_TAIL_S for s in segs],
            words=words,
        )


def _nearest(points: list[float], t: float, window: float) -> float | None:
    best = None
    for p in points:
        if abs(p - t) <= window and (best is None or abs(p - t) < abs(best - t)):
            best = p
    return best


def _outside_word(t: float, words: list[tuple[float, float]], *, is_start: bool) -> float:
    for a, b in words:
        if a < t < b:
            return max(0.0, a - START_LEAD_S) if is_start else b + 0.1
    return t


def snap(t: float, points: EditPoints, window: float, *, is_start: bool) -> tuple[float, str]:
    """Move boundary ``t`` to the best edit point within ``±window`` seconds.

    Returns:
        ``(new time, human-readable note)``.
    """
    sentence = points.sentence_starts if is_start else points.sentence_ends
    for label, candidates in (("scene cut", points.cuts), ("pause", points.pauses),
                              ("sentence", sentence)):  # fmt: skip
        hit = _nearest(candidates, t, window)
        if hit is not None:
            moved = _outside_word(hit, points.words, is_start=is_start)
            return moved, f"{'start' if is_start else 'end'} snapped {moved - t:+.1f}s to {label}"
    moved = _outside_word(t, points.words, is_start=is_start)
    if moved != t:
        return moved, f"{'start' if is_start else 'end'} moved {moved - t:+.1f}s out of a word"
    return t, f"{'start' if is_start else 'end'} kept (no edit point within {window:g}s)"
