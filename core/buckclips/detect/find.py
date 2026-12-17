"""Find a moment the user describes ("when I clutch the 1v4", "the Lord Byron story").

``detect.find`` holds the description (ADR 0038). It steers detection two ways:

1. **New candidates where it happens.** A moment people talk about may never peak in
   loudness or chat (a quiet story on a podcast). So clips are also made around the
   places it is found: in the transcript by matching words (always, free), and by
   the bulk model reading the transcript (when a model is set up; see ``rank.py``).
2. **Ranking by match.** Every candidate gets a 0..1 *match*: how well it shows the
   described moment. The final score leans on it (``FIND_WEIGHT``), so clips of the
   moment come first and the rest of the picks fill in after them.

Word matching works without any AI: the description's words (stop words dropped,
light stemming, rare words counting more) are looked for in windows of consecutive
transcript lines. A window that holds most of them is a match.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from buckclips.config import DetectSettings
from buckclips.detect.fusion import Fusion
from buckclips.detect.snap import EditPoints, snap
from buckclips.models import Segment, Transcript
from buckclips.models.candidates import Candidate, ClipKind, WhyRecord

#: How much of a clip's final score is its match when ``detect.find`` is set.
FIND_WEIGHT = 0.6
MIN_TEXT_MATCH = 0.5  # a window must hold this share of the description's words
_WINDOW_S = 25.0  # longest stretch of transcript one match may span
_CONTEXT_BEFORE_S = 4.0  # a found moment's clip starts a little before it

_STOP = frozenset(
    [
        "a", "about", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "clip",
        "clips", "do", "does", "find", "for", "from", "get", "got", "had", "has", "have", "he",
        "her", "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "just", "me",
        "moment", "moments", "my", "of", "on", "or", "our", "part", "parts", "scene", "she",
        "show", "showing", "shows", "so", "some", "talk", "talking", "talks", "that", "the",
        "their", "them", "then", "there", "they", "this", "those", "to", "up", "us", "was", "we",
        "were", "what", "when", "where", "which", "while", "who", "why", "will", "with", "you",
        "your",
    ]
)  # fmt: skip
_WORD = re.compile("[\\w\u0900-\u097f]+")  # letters, digits, and Devanagari with its signs


def words_of(text: str) -> list[str]:
    """Lower-case words of ``text`` (NFKC, apostrophes kept inside words)."""
    text = unicodedata.normalize("NFKC", text).lower().replace("’", "'")
    return _WORD.findall(text.replace("'", ""))


def stem(word: str) -> str:
    """A light English stem, so "clutching" finds "clutch" and "stories" finds "story"."""
    for suffix, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + keep
    return word


def keywords(query: str) -> list[str]:
    """The description's searchable words (stemmed, without stop words or repeats)."""
    out: list[str] = []
    for w in words_of(query):
        s = stem(w)
        if w in _STOP or len(w) < 2 or s in out:
            continue
        out.append(s)
    return out


@dataclass(frozen=True)
class Match:
    """A stretch of the source where the described moment is found."""

    start: float
    end: float
    score: float  # 0..1
    source: str  # "text" (word matching) or "ai" (the model read the transcript)
    text: str = ""  # the transcript lines it was found in
    reason: str = ""  # why the model thinks it's the moment (AI finds only)


def text_matches(transcript: Transcript | None, query: str, limit: int = 20) -> list[Match]:
    """Where the transcript says the description's words, best first, not overlapping.

    A window of consecutive lines (at most ``_WINDOW_S``) scores the share of the
    keywords it holds, each weighted by how rare it is in the transcript, so "Byron"
    counts for more than "love". The whole description said as a phrase scores 1.
    """
    keys = keywords(query)
    if transcript is None or not keys or not transcript.segments:
        return []
    segs = [s for s in transcript.segments if s.text.strip()]
    stems = [{stem(w) for w in words_of(s.text)} for s in segs]
    n = len(segs)
    idf = {k: math.log((n + 1) / (1 + sum(k in st for st in stems))) + 1.0 for k in keys}
    total = sum(idf.values())
    phrase = " ".join(words_of(query))
    found: list[Match] = []
    for i in range(n):
        seen: set[str] = set()
        text_parts: list[str] = []
        for j in range(i, n):
            if segs[j].end - segs[i].start > _WINDOW_S and j > i:
                break
            seen |= stems[j] & set(keys)
            text_parts.append(segs[j].text.strip())
            score = sum(idf[k] for k in seen) / total
            if len(phrase) > 3 and phrase in " ".join(words_of(" ".join(text_parts))):
                score = 1.0
            if score >= MIN_TEXT_MATCH:
                found.append(Match(segs[i].start, segs[j].end, round(score, 3), "text",
                                   " ".join(text_parts)))  # fmt: skip
                break  # the shortest window from line i that matches
    return pick_matches(found, limit)


def pick_matches(found: Sequence[Match], limit: int) -> list[Match]:
    """Best matches first, dropping any that overlaps a better one."""
    kept: list[Match] = []
    for m in sorted(found, key=lambda m: (-m.score, m.end - m.start, m.start)):
        if all(m.end <= k.start or m.start >= k.end for k in kept):
            kept.append(m)
        if len(kept) >= limit:
            break
    return kept


def moment_candidate(
    m: Match,
    cid: str,
    fusion: Fusion,
    cfg: DetectSettings,
    points: EditPoints,
    duration: float,
    why_at: Callable[[int], WhyRecord],
) -> Candidate | None:
    """A short clip around a found moment: a little before it, then what follows.

    Clips shorter than ``min_s`` grow mostly forwards (the answer comes after the
    question); longer ones keep the start and end at ``max_s``. Ends snap to
    sentences and cuts like every other candidate.
    """
    sc = cfg.short
    start = max(0.0, m.start - _CONTEXT_BEFORE_S)
    end = min(duration, max(m.end + sc.post_roll_min_s, start + sc.min_s))
    if end - start < sc.min_s:  # near the end of the video: grow backwards instead
        start = max(0.0, end - sc.min_s)
    if end - start > sc.max_s:
        end = start + sc.max_s
    start, note_a = snap(start, points, sc.snap_window_s, is_start=True)
    end, note_b = snap(end, points, sc.snap_window_s, is_start=False)
    start, end = max(0.0, start), min(duration, end)
    if end - start < min(sc.min_s, duration) * 0.8:
        return None
    hop = fusion.hop_s
    h = fusion.fused
    a, b = int(start / hop), max(int(start / hop) + 1, min(len(h), int(end / hop)))
    if a >= len(h):
        return None
    peak = a + int(np.argmax(h[a:b]))
    signal_score = float(0.6 * h[peak] + 0.4 * h[a:b].mean())
    why = why_at(peak)
    why.boundary_notes = [note_a, note_b]
    why.find = _found(m, m.score)
    return Candidate(
        id=cid,
        kind=ClipKind.SHORT,
        start=round(start, 3),
        end=round(end, 3),
        peak=round(peak * hop, 2),
        signal_score=round(signal_score, 4),
        score=round(signal_score, 4),
        categories=[],
        why=why,
    )


def _found(m: Match, score: float) -> dict[str, object]:
    """The ``why.find`` record of a clip that shows ``m``."""
    found: dict[str, object] = {"match": score, "source": m.source, "text": m.text[:300]}
    if m.reason:
        found["reason"] = m.reason[:200]
    return found


def overlap(c: Candidate, m: Match) -> float:
    """Share of the found moment that ``c`` shows (0..1)."""
    inter = max(0.0, min(c.end, m.end) - max(c.start, m.start))
    return inter / max(0.5, m.end - m.start)


def tag_overlaps(cands: Sequence[Candidate], matches: Sequence[Match]) -> None:
    """Record on each candidate the best found moment it shows most of."""
    for c in cands:
        best = max(matches, key=lambda m: m.score * min(1.0, overlap(c, m)), default=None)
        if best is None or overlap(c, best) < 0.5:
            continue
        score = round(best.score * min(1.0, overlap(c, best)), 3)
        current = c.why.find or {}
        if score > float(current.get("match", 0.0) or 0.0):  # type: ignore[arg-type]
            c.why.find = _found(best, score)


def add_moments(
    shorts: list[Candidate],
    matches: Sequence[Match],
    *,
    prefix: str,
    make: Callable[[Match, str], Candidate | None],
    max_overlap: float,
) -> list[Candidate]:
    """``shorts`` plus clips made around found moments no existing candidate shows.

    Existing candidates that already show a moment are tagged with it instead.
    """
    tag_overlaps(shorts, matches)
    out = list(shorts)
    n = 0
    for m in matches:
        if any(overlap(c, m) >= 0.5 for c in out):
            continue
        n += 1
        cand = make(m, f"{prefix}{n:02d}")
        if cand is None:
            continue
        inter = [max(0.0, min(cand.end, k.end) - max(cand.start, k.start)) for k in out]
        if any(
            x > max_overlap * min(cand.duration, k.duration)
            for x, k in zip(inter, out, strict=True)
        ):
            # It would duplicate a clip that holds part of the moment: tag that one.
            tag_overlaps(out, [m])
            continue
        out.append(cand)
    return out


def match_of(c: Candidate) -> float:
    """The candidate's match with the described moment (0..1), from any source.

    The ranking model's own judgement wins when it gave one.
    """
    if c.why.llm and isinstance(c.why.llm.get("match"), int | float):
        return float(c.why.llm["match"]) / 100  # type: ignore[arg-type]
    if c.why.find and isinstance(c.why.find.get("match"), int | float):
        return float(c.why.find["match"])  # type: ignore[arg-type]
    return 0.0


def transcript_lines(
    transcript: Transcript, chunk_chars: int = 12000
) -> list[list[tuple[str, Segment]]]:
    """The transcript as numbered lines (``L1``, ``L2`` …), in chunks of about ``chunk_chars``."""
    chunks: list[list[tuple[str, Segment]]] = [[]]
    size = 0
    for i, seg in enumerate(s for s in transcript.segments if s.text.strip()):
        line = (f"L{i + 1}", seg)
        if size > chunk_chars and chunks[-1]:
            chunks.append([])
            size = 0
        chunks[-1].append(line)
        size += len(seg.text) + 16
    return [c for c in chunks if c]
