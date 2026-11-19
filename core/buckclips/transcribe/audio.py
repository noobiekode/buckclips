"""Audio loading and silence-aware chunking for long recordings.

Multi-hour VODs are transcribed in ~10-minute chunks so that progress is visible,
memory stays bounded, and a crash or Ctrl+C resumes from the last finished chunk.
Chunk boundaries are moved to the quietest moment near the target so a cut rarely
falls in the middle of a word.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float32]


@dataclass(frozen=True)
class Chunk:
    index: int
    start: float  # seconds
    end: float


def load_wav(path: Path) -> tuple[npt.NDArray[np.int16], int]:
    """Memory-map a 16-bit mono WAV written by ``ingest.analysis``.

    Returns:
        ``(samples, sample_rate)``: samples stay on disk until sliced, so a 6 h file
        costs no RAM up front.

    Raises:
        ValueError: The file isn't 16-bit mono PCM.
    """
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise ValueError(f"{path} must be 16-bit mono PCM")
        rate = wav.getframerate()
        frames = wav.getnframes()
    data_offset = _data_offset(path)
    samples = np.memmap(path, dtype="<i2", mode="r", offset=data_offset, shape=(frames,))
    return np.asarray(samples), rate


def _data_offset(path: Path) -> int:
    # Find the "data" chunk instead of assuming a 44-byte header: ffmpeg may write
    # extra chunks (LIST/INFO) before it.
    with path.open("rb") as fh:
        header = fh.read(12)
        if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            raise ValueError(f"{path} is not a WAV file")
        while True:
            chunk = fh.read(8)
            if len(chunk) < 8:
                raise ValueError(f"{path}: no data chunk")
            size = int.from_bytes(chunk[4:8], "little")
            if chunk[:4] == b"data":
                return fh.tell()
            fh.seek(size + (size & 1), 1)  # chunks are word-aligned


def to_float(samples: npt.NDArray[np.int16]) -> FloatArray:
    """int16 PCM → float32 in [-1, 1), the format Whisper backends expect."""
    return (samples.astype(np.float32) / 32768.0).astype(np.float32)


def plan_chunks(
    samples: npt.NDArray[np.int16],
    rate: int,
    *,
    target_s: float = 600.0,
    search_s: float = 20.0,
    frame_s: float = 0.25,
) -> list[Chunk]:
    """Split audio into ~``target_s`` chunks with boundaries at local silence.

    Around each nominal boundary we look ``search_s`` either side and pick the
    ``frame_s`` window with the lowest RMS energy.
    """
    total = len(samples) / rate
    if total <= target_s * 1.25:
        return [Chunk(0, 0.0, total)]
    frame = int(rate * frame_s)
    search_s = min(search_s, target_s * 0.25)
    bounds = [0.0]
    nominal = target_s
    while nominal < total - target_s * 0.25:
        lo = max(bounds[-1] + target_s * 0.5, nominal - search_s)
        hi = min(total - frame_s, nominal + search_s)
        a, b = int(lo * rate), int(hi * rate)
        window = samples[a:b].astype(np.float32)
        n = len(window) // frame
        if n == 0:
            cut = nominal
        else:
            energy = np.sqrt(np.mean(window[: n * frame].reshape(n, frame) ** 2, axis=1))
            centres = lo + (np.arange(n) + 0.5) * frame_s
            # Among (near-)equally quiet frames, prefer the one closest to the
            # nominal boundary so chunks stay close to the target length.
            quiet = energy <= energy.min() * 1.05 + 1.0
            distance = np.where(quiet, np.abs(centres - nominal), np.inf)
            cut = float(centres[int(np.argmin(distance))])
        bounds.append(cut)
        nominal = cut + target_s
    bounds.append(total)
    return [Chunk(i, bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]
