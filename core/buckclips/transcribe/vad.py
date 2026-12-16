"""Voice activity detection: find where someone is talking before running Whisper.

Gameplay VODs are mostly game audio and music. Whisper decodes every 30 s window
it's given, and over game audio it loops ("दो दो दो …" to the token limit), which
is both wrong and slow: on a Hindi gameplay stream, a busy stretch transcribed at
1.2× realtime against 7.8× for a talky one. Silencing the non-speech samples first
removes both problems while keeping every timestamp on the original timeline.

Silero VAD (MIT) is used when installed (it is on Apple Silicon, where torch is
already present for mlx-whisper). Without it, transcription runs on the full audio
and the stage says so.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass
from functools import cache
from typing import Any

import numpy as np

from buckclips.transcribe.audio import FloatArray

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
# Silero processes fixed windows; long audio goes through in blocks to bound memory.
_BLOCK_S = 600


@dataclass(frozen=True)
class SpeechSpan:
    """A stretch of speech, in seconds relative to the audio passed in."""

    start: float
    end: float


def vad_available() -> bool:
    """Whether Silero VAD can be imported."""
    try:
        import silero_vad  # noqa: F401
    except ImportError:
        return False
    return True


@cache
def _model() -> Any:
    from silero_vad import load_silero_vad

    with warnings.catch_warnings():
        # Silero ships a TorchScript model; torch warns that jit.load is deprecated,
        # which users can do nothing about.
        warnings.filterwarnings("ignore", category=FutureWarning, module=r"torch\.jit")
        return load_silero_vad(onnx=False)


def merge_spans(
    spans: list[SpeechSpan], *, pad_s: float, merge_gap_s: float, total_s: float
) -> list[SpeechSpan]:
    """Pad spans, clamp them to the audio, and merge the ones closer than ``merge_gap_s``.

    Padding keeps word onsets and trailing syllables the VAD clips; merging small
    gaps keeps a sentence with a pause in it as one piece for Whisper.
    """
    out: list[SpeechSpan] = []
    for s in sorted(spans, key=lambda s: s.start):
        start, end = max(0.0, s.start - pad_s), min(total_s, s.end + pad_s)
        if out and start - out[-1].end <= merge_gap_s:
            out[-1] = SpeechSpan(out[-1].start, max(out[-1].end, end))
        else:
            out.append(SpeechSpan(start, end))
    return out


def detect_speech(
    audio: FloatArray,
    *,
    threshold: float = 0.5,
    min_speech_s: float = 0.25,
    pad_s: float = 0.3,
    merge_gap_s: float = 1.0,
) -> list[SpeechSpan] | None:
    """Speech spans in 16 kHz mono ``audio``, or ``None`` if no VAD is installed.

    Args:
        audio: Float samples in [-1, 1] at 16 kHz.
        threshold: Silero speech probability threshold.
        min_speech_s: Shorter detections are ignored (clicks, single shouts in game audio).
        pad_s: Seconds added on both sides of each span.
        merge_gap_s: Spans separated by less than this are merged.

    Returns:
        Merged spans in seconds, or ``None`` when Silero isn't installed.
    """
    try:
        import torch
        from silero_vad import get_speech_timestamps
    except ImportError:
        return None
    model = _model()
    total_s = len(audio) / SAMPLE_RATE
    raw: list[SpeechSpan] = []
    block = _BLOCK_S * SAMPLE_RATE
    for offset in range(0, len(audio), block):
        piece = torch.from_numpy(np.ascontiguousarray(audio[offset : offset + block]))
        stamps = get_speech_timestamps(
            piece,
            model,
            threshold=threshold,
            sampling_rate=SAMPLE_RATE,
            min_speech_duration_ms=int(min_speech_s * 1000),
            return_seconds=True,
        )
        base = offset / SAMPLE_RATE
        raw += [SpeechSpan(base + float(t["start"]), base + float(t["end"])) for t in stamps]
        model.reset_states()
    return merge_spans(raw, pad_s=pad_s, merge_gap_s=merge_gap_s, total_s=total_s)


#: Less speech than this in a chunk: Whisper isn't run on it at all.
MIN_SPEECH_S = 2.0
#: Whisper's input window (seconds); shorter audio is padded to it.
WHISPER_WINDOW_S = 30.0


def speech_regions(
    spans: list[SpeechSpan],
    *,
    total_s: float,
    merge_gap_s: float = 8.0,
    pad_s: float = 1.0,
    min_speech_s: float = MIN_SPEECH_S,
) -> list[SpeechSpan]:
    """The parts of a chunk worth sending to Whisper: speech, with a little context.

    Spans closer than ``merge_gap_s`` become one region (Whisper reads a sentence
    better with its neighbours), each padded by ``pad_s``. Whisper decodes every
    30-second window it's given, silent or not, and on long muted stretches it can
    loop for minutes (a 10-minute music-only chunk took 13 minutes in testing), so
    long silences are skipped instead. Returns no regions when there is less than
    ``min_speech_s`` of speech in total.
    """
    if sum(s.end - s.start for s in spans) < min_speech_s:
        return []
    regions = merge_spans(spans, pad_s=pad_s, merge_gap_s=merge_gap_s, total_s=total_s)
    # Whisper pads every input to a 30 s window, so a 5 s region costs as much as 30 s.
    # Neighbours that fit in one window together are sent together (the gap between
    # them is muted), so this never decodes more windows than the whole chunk would.
    packed: list[SpeechSpan] = []
    for r in regions:
        if packed and r.end - packed[-1].start <= WHISPER_WINDOW_S:
            packed[-1] = SpeechSpan(packed[-1].start, r.end)
        else:
            packed.append(r)
    return packed


def mute_outside(audio: FloatArray, spans: list[SpeechSpan]) -> FloatArray:
    """A copy of ``audio`` with everything outside ``spans`` set to silence.

    Silence rather than cutting keeps every timestamp Whisper returns on the original
    timeline, and works with any backend; Whisper skips silent windows quickly.
    """
    out = np.zeros_like(audio)
    for s in spans:
        a, b = int(s.start * SAMPLE_RATE), int(s.end * SAMPLE_RATE)
        out[a:b] = audio[a:b]
    return out
