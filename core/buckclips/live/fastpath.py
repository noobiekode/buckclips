"""Fast path: spot a moment from chat and loudness within seconds (ADR 0027, L3a).

Cheap, model-free, run every couple of seconds on 1-second bins:

- **Loudness:** RMS level (dB) of each second of ``audio.pcm``, smoothed over 3 s.
- **Chat:** messages per second, summed over 10 s (chat reacts over several seconds).

Each is compared with **this stream's** last 5 minutes using a robust z-score (median
and MAD, as ``detect.fusion`` does for VODs), so "loud" means loud for this stream
and "busy chat" means busy for this channel. A Poisson floor keeps a quiet chat's
z-score from exploding on a couple of messages.

A moment fires when loudness or chat clears its threshold, after a minute of
history (no baseline before that) and not within ``cooldown_s`` of the last one.
Chat reacts a few seconds *after* the play, so a chat-triggered moment is placed at
the loudest second shortly before the chat burst when there is one.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]

BASELINE_S = 300  # seconds of history the baseline is measured on
MIN_HISTORY_S = 60
_AUDIO_SMOOTH_S = 3
_CHAT_WINDOW_S = 10
_RECENT_EXCLUDE_S = 15  # don't let the spike itself into its own baseline
_CHAT_LOOKBACK_S = 15  # a chat burst reacts to something up to ~15 s earlier
_CHAT_REACTION_S = 3  # typical delay from a play to chat reacting (stream latency aside)
_SILENCE_DB = -70.0
# A chat burst needs at least this many messages in 10 s, whatever the statistics say:
# on a near-silent channel a handful of messages is "unusual" but not a moment, and
# every false trigger costs a draft render (8 works well in practice).
_MIN_CHAT_BURST = 8


@dataclass(frozen=True)
class Moment:
    t: float  # stream time of the moment
    trigger: str  # "audio" or "chat"
    z: float


def loudness_db(samples: NDArray[np.int16], rate: int) -> FloatArray:
    """RMS level per whole second, in dBFS."""
    n = len(samples) // rate
    if n == 0:
        return np.zeros(0)
    x = samples[: n * rate].astype(np.float64).reshape(n, rate) / 32768.0
    rms = np.sqrt((x**2).mean(axis=1))
    out: FloatArray = 20 * np.log10(np.maximum(rms, 10 ** (_SILENCE_DB / 20)))
    return out


def chat_counts(times: list[float], seconds: int) -> FloatArray:
    """Messages per second for stream seconds ``[0, seconds)``."""
    counts = np.zeros(seconds)
    for t in times:
        i = int(t)
        if 0 <= i < seconds:
            counts[i] += 1
    return counts


def _rolling(x: FloatArray, w: int, how: str) -> FloatArray:
    if len(x) < w:
        return np.zeros(0)
    c = np.convolve(x, np.ones(w), mode="valid")
    out: FloatArray = c / w if how == "mean" else c
    return out


def robust_z(value: float, history: FloatArray, floor: float) -> float:
    """How unusual ``value`` is against ``history`` (median / scaled MAD, floored)."""
    if history.size == 0:
        return 0.0
    med = float(np.median(history))
    mad = float(np.median(np.abs(history - med))) * 1.4826
    return (value - med) / max(mad, floor)


class SpikeDetector:
    """Stateful: call :meth:`check` with everything recorded so far; it returns a new
    moment at most once per ``cooldown_s``."""

    def __init__(self, audio_z: float, chat_z: float, cooldown_s: float) -> None:
        self.audio_z, self.chat_z, self.cooldown_s = audio_z, chat_z, cooldown_s
        self.last_t: float | None = None
        self._next = MIN_HISTORY_S  # first second not yet looked at

    def scan(self, loud: FloatArray, chat: FloatArray | None) -> list[Moment]:
        """Check every second not looked at yet, in order.

        Checking only the newest second would skip a spike whenever the caller was
        late (a busy machine); scanning also lets a finished recording be processed.
        """
        found = []
        for now in range(self._next, len(loud) + 1):
            m = self.check(loud[:now], chat[:now] if chat is not None else None)
            if m is not None:
                found.append(m)
        self._next = max(self._next, len(loud) + 1)
        return found

    def check(self, loud: FloatArray, chat: FloatArray | None) -> Moment | None:
        """Look at the newest seconds of ``loud`` (dB per second) and ``chat``.

        Args:
            loud: Loudness per second since stream time 0.
            chat: Chat messages per second since stream time 0 (None: no chat).
        """
        now = len(loud)
        if now < MIN_HISTORY_S:
            return None
        if self.last_t is not None and now - self.last_t < self.cooldown_s:
            return None
        lo = max(0, now - BASELINE_S)
        moment: Moment | None = None

        smooth = _rolling(loud[lo:now], _AUDIO_SMOOTH_S, "mean")
        if smooth.size > _RECENT_EXCLUDE_S:
            history = smooth[:-_RECENT_EXCLUDE_S]
            recent = smooth[-_RECENT_EXCLUDE_S:]
            k = int(np.argmax(recent))
            # A floor of 1.5 dB: very steady audio would make tiny changes look huge.
            z = robust_z(float(recent[k]), history, 1.5)
            if z >= self.audio_z:
                t = lo + len(history) + k + _AUDIO_SMOOTH_S / 2
                moment = Moment(t=float(t), trigger="audio", z=round(z, 2))

        if chat is not None and len(chat) >= now:
            sums = _rolling(chat[lo:now], _CHAT_WINDOW_S, "sum")
            if sums.size > _RECENT_EXCLUDE_S:
                history = sums[:-_RECENT_EXCLUDE_S]
                current = float(sums[-1])
                # Poisson floor: with ~2 messages per 10 s, 6 isn't a 10-sigma event.
                floor = max(1.0, float(np.sqrt(max(np.median(history), 1.0))))
                z = robust_z(current, history, floor)
                stronger = moment is None or z / self.chat_z > moment.z / self.audio_z
                if current >= _MIN_CHAT_BURST and z >= self.chat_z and stronger:
                    moment = Moment(t=self._chat_moment(loud, chat, now), trigger="chat",
                                    z=round(z, 2))  # fmt: skip

        if moment is not None:
            self.last_t = now
        return moment

    @staticmethod
    def _chat_moment(loud: FloatArray, chat: FloatArray, now: int) -> float:
        """Where the moment behind a chat burst is.

        The burst starts at the first busy second of the last 10 s. Chat reacts a few
        seconds after the play, so the moment is the loudest second shortly before
        the burst if it stands out; otherwise a typical reaction delay earlier.
        """
        recent = chat[now - _CHAT_WINDOW_S : now]
        busy = np.flatnonzero(recent >= max(2.0, float(np.median(chat[:now])) + 1))
        burst = now - _CHAT_WINDOW_S + (int(busy[0]) if busy.size else 0)
        a, b = max(0, burst - _CHAT_LOOKBACK_S), max(1, burst)
        if b - a >= 3:
            k = a + int(np.argmax(loud[a:b]))
            history = loud[max(0, a - BASELINE_S) : a]
            if robust_z(float(loud[k]), history, 1.5) >= 2.0:
                return float(k)
        return float(max(0, burst - _CHAT_REACTION_S))
