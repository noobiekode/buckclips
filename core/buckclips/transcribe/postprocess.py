"""Clean up raw recogniser output: hallucinations and broken word timings."""

from __future__ import annotations

import re
import zlib

from buckclips.models.transcript import Segment, Word

# Phrases Whisper is known to invent over silence or music (it learned them from
# YouTube outros and subtitle credits). Only dropped when the segment is short and
# the recogniser was unsure, so real speech containing them survives.
_PHANTOM_PHRASES = {
    "thank you for watching",
    "thanks for watching",
    "thank you",
    "please subscribe",
    "subtitles by the amara.org community",
    "you",
    "bye",
}
_NORMALISE = re.compile(r"[^\w\s]")
MIN_WORD_S = 0.05


# Whisper's repetition check is gzip size on UTF-8 bytes, with a 2.4 threshold tuned
# on Latin text. Devanagari and other scripts take 2–3 bytes per character and
# compress far better as bytes, so ordinary Hindi measured 2.45–3.6 and always
# tripped it: every window was re-decoded at higher temperatures (3–6× slower, and
# worse text). The threshold is scaled by how much better each script compresses.
_WHISPER_RATIO = 2.4
# fmt: off
_THREE_BYTE_SCRIPTS = frozenset((
    "hi", "mr", "ne", "sa", "bn", "as", "pa", "gu", "or", "ta", "te", "kn", "ml",  # Indic
    "si", "th", "lo", "km", "my", "bo", "ja", "zh", "ko", "yue", "ka", "am",
))
_TWO_BYTE_SCRIPTS = frozenset((
    "ru", "uk", "be", "bg", "sr", "mk", "kk", "tt", "ba", "el",  # Cyrillic, Greek
    "he", "yi", "ar", "fa", "ur", "ps", "sd", "hy",  # Hebrew, Arabic, Armenian
))
# fmt: on
# Our own per-segment loop threshold, on script-neutral character ratios.
LOOP_RATIO = 2.6


def whisper_compression_threshold(language: str | None) -> float:
    """Whisper's ``compression_ratio_threshold`` adjusted for the language's script."""
    lang = (language or "").split("-")[0]
    if lang in _THREE_BYTE_SCRIPTS:
        return round(_WHISPER_RATIO * 1.7, 2)
    if lang in _TWO_BYTE_SCRIPTS:
        return round(_WHISPER_RATIO * 1.4, 2)
    return _WHISPER_RATIO


def compression_ratio(text: str) -> float:
    """Repetitiveness of ``text``, comparable across scripts.

    Each distinct character is mapped to one byte before compressing, so a Hindi
    sentence scores like an English one and only real loops ("दो दो दो …") score high.
    """
    if not text:
        return 0.0
    codes: dict[str, int] = {}
    data = bytes(codes.setdefault(c, len(codes) % 256) for c in text)
    return len(data) / len(zlib.compress(data))


def _norm(text: str) -> str:
    return _NORMALISE.sub("", text.lower()).strip()


def is_hallucination(seg: Segment) -> bool:
    """Heuristics on Whisper's own confidence statistics.

    * ``no_speech_prob > 0.6`` with ``avg_logprob < -1`` is Whisper's own "this was
      silence" rule; backends don't always apply it.
    * A script-neutral :func:`compression_ratio` above ``LOOP_RATIO`` means a decoder
      loop ("ha ha ha ha …"). Whisper's own ratio isn't used: it is measured on UTF-8
      bytes and flags ordinary Hindi as repetitive.
    * A short, low-confidence segment consisting of a known phantom phrase.
    """
    if (
        seg.no_speech_prob is not None
        and seg.avg_logprob is not None
        and seg.no_speech_prob > 0.6
        and seg.avg_logprob < -1.0
    ):
        return True
    if compression_ratio(seg.text) > LOOP_RATIO:
        return True
    unsure = (seg.no_speech_prob or 0) > 0.3 or (seg.avg_logprob or 0) < -0.7
    return _norm(seg.text) in _PHANTOM_PHRASES and (seg.end - seg.start) < 4 and unsure


def collapse_repeats(segments: list[Segment], max_repeats: int = 2) -> list[Segment]:
    """Drop the 3rd+ consecutive segment with identical text (decoder loops)."""
    out: list[Segment] = []
    run = 0
    for seg in segments:
        if out and _norm(seg.text) == _norm(out[-1].text) and _norm(seg.text):
            run += 1
            if run >= max_repeats:
                continue
        else:
            run = 0
        out.append(seg)
    return out


def repair_words(words: list[Word], seg_start: float, seg_end: float) -> list[Word]:
    """Make word timings usable: clamp into the segment, ensure order, and give
    zero-length words a minimal duration (instead of dropping them, which would
    lose caption text)."""
    fixed: list[Word] = []
    prev_end = seg_start
    for i, w in enumerate(words):
        start = min(max(w.start, prev_end, seg_start), seg_end)
        end = min(max(w.end, start), seg_end)
        if end - start < MIN_WORD_S:
            nxt = words[i + 1].start if i + 1 < len(words) else seg_end
            end = min(start + MIN_WORD_S, max(nxt, start + 0.001), seg_end)
            if end <= start:
                end = start + 0.001
        fixed.append(w.model_copy(update={"start": round(start, 3), "end": round(end, 3)}))
        prev_end = end
    return fixed


def offset_segment(seg: Segment, offset: float) -> Segment:
    """Shift a chunk-relative segment onto the source timeline."""
    return seg.model_copy(
        update={
            "start": round(seg.start + offset, 3),
            "end": round(seg.end + offset, 3),
            "words": [
                w.model_copy(update={"start": w.start + offset, "end": w.end + offset})
                for w in seg.words
            ],
        }
    )


def clean_segments(segments: list[Segment], chunk_end: float) -> tuple[list[Segment], int]:
    """Filter hallucinations, collapse loops and repair word timings.

    Returns:
        ``(clean segments, number dropped)``.
    """
    kept = [s for s in segments if not is_hallucination(s) and s.text.strip()]
    kept = collapse_repeats(kept)
    out = []
    for seg in kept:
        end = min(max(seg.end, seg.start), chunk_end)
        if end <= seg.start:
            continue
        words = repair_words(seg.words, seg.start, end)
        out.append(seg.model_copy(update={"end": end, "words": words}))
    return out, len(segments) - len(out)
