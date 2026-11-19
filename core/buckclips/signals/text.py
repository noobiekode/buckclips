"""Transcript and chat signals, driven by editable TOML lexicons.

``transcript.cues``: what the streamer says: hype/shock/fail/funny phrases,
exclamations, and talking much faster than their own norm.

``chat.velocity``: distinct chatters per window. Counting *people* rather than
messages keeps one spammer from looking like a hype moment.

``chat.hype``: emote and reaction-token hits, with per-category events
(funny/hype/shock/fail) that later suggest the clip's category.
"""

from __future__ import annotations

import re
import tomllib
from functools import cache
from importlib import resources

import numpy as np

from buckclips.models.signals import SignalEvent, SignalSeries
from buckclips.signals.base import FloatArray, SignalInputs, series, unavailable

_CHAT_WINDOW_S = 5.0
_RATE_WINDOW_S = 10.0

# Word boundaries: Python's \w excludes Indic vowel signs and viramas, so the whole
# Indic Unicode range counts as "word" too, or "मर गया" would match inside "मर गयाब".
_WORD = r"\w'\u0900-\u0DFF"
# Whisper spells Devanagari inconsistently: nukta (ज़/ज) and chandrabindu/anusvara
# (हँ/हं) vary between runs. Both sides of a match are normalised the same way.
_INDIC_FOLD = str.maketrans({"\u093c": None, "\u0901": "\u0902"})


def fold_text(text: str) -> str:
    """Normalise text for lexicon matching (case is handled by the regex)."""
    return text.translate(_INDIC_FOLD)


@cache
def load_lexicon(name: str) -> dict[str, dict[str, object]]:
    """Load ``signals/lexicons/<name>.toml``; empty dict if it doesn't exist."""
    res = resources.files("buckclips.signals").joinpath("lexicons", f"{name}.toml")
    if not res.is_file():
        return {}
    return tomllib.loads(res.read_text(encoding="utf-8"))


def _phrase_patterns(
    lexicon: dict[str, dict[str, object]],
) -> list[tuple[str, float, re.Pattern[str]]]:
    out = []
    for category, spec in lexicon.items():
        weight = float(spec.get("weight", 1.0))  # type: ignore[arg-type]
        phrases = [str(p) for p in spec.get("phrases", [])]  # type: ignore[attr-defined]
        if not phrases:
            continue
        folded = sorted({fold_text(p) for p in phrases}, key=len, reverse=True)
        alternation = "|".join(re.escape(p) for p in folded)
        out.append(
            (category, weight, re.compile(rf"(?<![{_WORD}])(?:{alternation})(?![{_WORD}])", re.I))
        )
    return out


def _box(values: FloatArray, window_bins: int) -> FloatArray:
    if window_bins <= 1:
        return values
    result: FloatArray = np.convolve(values, np.ones(window_bins), mode="same")
    return result


class TranscriptCues:
    names: tuple[str, ...] = ("transcript.cues",)

    def compute(self, inputs: SignalInputs) -> list[SignalSeries]:
        hop_s = inputs.hop_s
        transcript = inputs.transcript
        if transcript is None or not transcript.segments:
            return [unavailable("transcript.cues", hop_s, "no speech")]
        language = (transcript.language or "en").split("-")[0]
        lexicon = load_lexicon(language)
        patterns = _phrase_patterns(lexicon)
        if language != "en":
            # Streamers code-switch, and Whisper keeps some English in Latin script
            # ("okay gg") even in another language's mode.
            patterns += _phrase_patterns(load_lexicon("en"))
        n = inputs.n_bins
        score = np.zeros(n)
        word_count = np.zeros(n)
        events: list[SignalEvent] = []

        for seg in transcript.segments:
            b = inputs.bin_of((seg.start + seg.end) / 2)
            text = fold_text(seg.text)
            for category, weight, pattern in patterns:
                hits = len(pattern.findall(text))
                if hits:
                    score[b] += weight * hits
                    events.append(SignalEvent(t=round(seg.start, 2), label=category, value=hits))
            # Exclamations and laughter are language-neutral excitement markers.
            score[b] += 0.3 * seg.text.count("!")
            for w in seg.words or []:
                word_count[inputs.bin_of(w.start)] += 1

        # Speech rate relative to the streamer's own median talking speed: rapid-fire
        # speech ("go go go push push") accompanies action even without keywords.
        k = max(1, round(_RATE_WINDOW_S / hop_s))
        rate = _box(word_count, k) / _RATE_WINDOW_S
        talking = rate > 0
        if talking.any():
            median_rate = float(np.median(rate[talking]))
            score += np.clip((rate - median_rate * 1.5) / max(median_rate, 0.5), 0, 2)
        note = None if lexicon else f"no lexicon for '{language}'; using neutral cues only"
        return [series("transcript.cues", score, hop_s, unit="cue score", note=note,
                       events=events)]  # fmt: skip


class ChatSignals:
    names: tuple[str, ...] = ("chat.velocity", "chat.hype")

    def compute(self, inputs: SignalInputs) -> list[SignalSeries]:
        hop_s = inputs.hop_s
        chat = inputs.chat
        if chat is None or not chat.available or not chat.messages:
            note = (chat.note if chat else None) or "no chat replay"
            return [unavailable(n, hop_s, note) for n in self.names]
        n = inputs.n_bins
        k = max(1, round(_CHAT_WINDOW_S / hop_s))

        lexicon = load_lexicon("chat")
        token_category: dict[str, str] = {}
        for category, spec in lexicon.items():
            for tok in spec.get("tokens", []):  # type: ignore[attr-defined]
                token_category[str(tok)] = category

        authors_per_bin: list[set[str]] = [set() for _ in range(n)]
        hype = np.zeros(n)
        category_counts: dict[str, FloatArray] = {c: np.zeros(n) for c in lexicon}
        for msg in chat.messages:
            b = inputs.bin_of(msg.t)
            authors_per_bin[b].add(msg.author)
            tokens = set(msg.emotes) | set(msg.text.split())
            hit_categories = {token_category[t] for t in tokens if t in token_category}
            if not hit_categories:
                hit_categories = {
                    token_category[t.lower()] for t in tokens if t.lower() in token_category
                }
            # one count per message, not per repeated emote: "KEKW KEKW KEKW" is one laugh
            if hit_categories:
                hype[b] += 1
                for c in hit_categories:
                    category_counts[c][b] += 1

        velocity = _distinct_in_window(authors_per_bin, k)
        hype_w = _box(hype, k)

        # Events: where each category's windowed count peaks well above its median.
        events: list[SignalEvent] = []
        for category, counts in category_counts.items():
            windowed = _box(counts, k)
            if not windowed.any():
                continue
            threshold = max(3.0, float(np.percentile(windowed, 99)))
            peaks = np.nonzero((windowed >= threshold) & (windowed == _local_max(windowed, k)))[0]
            events += [
                SignalEvent(t=round(i * hop_s, 2), label=category, value=float(windowed[i]))
                for i in peaks
            ]
        return [
            series("chat.velocity", velocity, hop_s, unit=f"chatters/{_CHAT_WINDOW_S:g}s"),
            series(
                "chat.hype",
                hype_w,
                hop_s,
                unit=f"reactions/{_CHAT_WINDOW_S:g}s",
                events=sorted(events, key=lambda e: e.t),
            ),
        ]


def _distinct_in_window(authors_per_bin: list[set[str]], window: int) -> FloatArray:
    """Exact number of distinct authors in a centred window of ``window`` bins.

    A sliding multiset (author -> number of bins in the window where they posted)
    makes this O(messages) instead of re-unioning sets for every bin.
    """
    from collections import Counter

    n = len(authors_per_bin)
    out = np.zeros(n)
    live: Counter[str] = Counter()
    half_lo = window // 2
    half_hi = window - 1 - half_lo
    # prime the window for bin 0: bins [0, half_hi]
    for b in range(min(half_hi + 1, n)):
        live.update(authors_per_bin[b])
    for i in range(n):
        out[i] = len(live)
        enter, leave = i + half_hi + 1, i - half_lo
        if enter < n:
            live.update(authors_per_bin[enter])
        if leave >= 0:
            live.subtract(authors_per_bin[leave])
            for a in authors_per_bin[leave]:
                if live[a] <= 0:
                    del live[a]
    return out


def _local_max(values: FloatArray, window: int) -> FloatArray:
    from numpy.lib.stride_tricks import sliding_window_view

    pad = window // 2
    padded = np.pad(values, (pad, window - 1 - pad), mode="edge")
    result: FloatArray = sliding_window_view(padded, window).max(axis=1)
    return result


class HeatmapSignal:
    """YouTube "most replayed" heatmap, resampled to the bin grid."""

    names: tuple[str, ...] = ("external.heatmap",)

    def compute(self, inputs: SignalInputs) -> list[SignalSeries]:
        hop_s = inputs.hop_s
        heat = inputs.source.heatmap
        if not heat:
            return [unavailable("external.heatmap", hop_s, "platform provides no heatmap")]
        centres = np.array([(h.start + h.end) / 2 for h in heat])
        values = np.array([h.value for h in heat])
        t = (np.arange(inputs.n_bins) + 0.5) * hop_s
        return [series("external.heatmap", np.interp(t, centres, values), hop_s, unit="0-1")]
