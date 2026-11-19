"""Audio signals: loudness, onsets (impacts/gunshots) and voice excitement.

Everything streams over the memory-mapped 16 kHz WAV in blocks, so a 6 h VOD
(~345 M samples) never has to fit in memory as floats or spectrograms.
"""

from __future__ import annotations

import numpy as np

from buckclips.models.signals import SignalSeries
from buckclips.signals.base import FloatArray, SignalInputs, mask_to_ranges, series, unavailable
from buckclips.transcribe.audio import load_wav

_N_FFT = 1024  # 64 ms at 16 kHz
_HOP = 512  # 32 ms
_BLOCK_S = 60.0
_EPS = 1e-10
_VOICE_BAND = (300.0, 3000.0)  # where shouting and screaming energy concentrates


def _bin_frames(per_frame: FloatArray, frame_times: FloatArray, hop_s: float, n_bins: int,
                how: str) -> FloatArray:  # fmt: skip
    """Aggregate per-STFT-frame values into ``hop_s`` bins (max or mean)."""
    idx = np.minimum((frame_times / hop_s).astype(np.int64), n_bins - 1)
    out = np.full(n_bins, -np.inf if how == "max" else 0.0)
    if how == "max":
        np.maximum.at(out, idx, per_frame)
        out[np.isinf(out)] = 0.0
        return out
    counts = np.bincount(idx, minlength=n_bins).astype(np.float64)
    sums = np.bincount(idx, weights=per_frame, minlength=n_bins)
    return np.divide(sums, counts, out=np.zeros(n_bins), where=counts > 0)


class AudioSignals:
    """``audio.loudness``, ``audio.onset``, ``audio.voice`` from one pass."""

    names: tuple[str, ...] = ("audio.loudness", "audio.onset", "audio.voice")

    def compute(self, inputs: SignalInputs) -> list[SignalSeries]:
        hop_s = inputs.hop_s
        path = inputs.workspace.path(inputs.media.audio)
        if not path.exists():
            return [unavailable(n, hop_s, "no audio file") for n in self.names]
        samples, rate = load_wav(path)
        n_bins = inputs.n_bins

        # Loudness: RMS level per bin in dBFS. (EBU R128 adds K-weighting; for
        # *relative* spikes within one stream, plain RMS ranks moments the same.)
        bin_len = int(rate * hop_s)
        usable = min(len(samples), n_bins * bin_len)
        sq_sum = np.zeros(n_bins)
        block = bin_len * 600
        for a in range(0, usable, block):
            seg = samples[a : min(a + block, usable)].astype(np.float64) / 32768.0
            k = len(seg) // bin_len
            if k:
                first = a // bin_len
                sq_sum[first : first + k] = (seg[: k * bin_len].reshape(k, bin_len) ** 2).sum(1)
        loudness = 10 * np.log10(sq_sum / max(bin_len, 1) + _EPS)

        # Spectral flux and voice-band energy from a blocked STFT.
        window = np.hanning(_N_FFT)
        freqs = np.fft.rfftfreq(_N_FFT, 1 / rate)
        voice = (freqs >= _VOICE_BAND[0]) & (freqs <= _VOICE_BAND[1])
        flux_parts, voice_parts, time_parts = [], [], []
        prev_mag: FloatArray | None = None
        block_len = int(_BLOCK_S * rate)
        for a in range(0, len(samples) - _N_FFT, block_len):
            seg = samples[a : min(a + block_len + _N_FFT, len(samples))].astype(np.float64)
            # Cap at block_len/HOP frames so consecutive blocks don't overlap.
            n_frames = min((len(seg) - _N_FFT) // _HOP + 1, block_len // _HOP)
            if n_frames <= 0:
                continue
            starts = np.arange(n_frames) * _HOP
            frames = seg[starts[:, None] + np.arange(_N_FFT)] * window
            mag = np.log1p(np.abs(np.fft.rfft(frames, axis=1)))
            # Flux = summed *increases* in log magnitude between frames: high for
            # sudden broadband events (shots, explosions, slams), low for steady music.
            stacked = mag if prev_mag is None else np.vstack([prev_mag[-1:], mag])
            diff = np.diff(stacked, axis=0)
            flux = np.maximum(diff, 0).sum(axis=1)
            if prev_mag is None:
                flux = np.concatenate([[0.0], flux])
            prev_mag = mag
            flux_parts.append(flux)
            voice_parts.append(mag[:, voice].mean(axis=1))
            time_parts.append((a + starts + _N_FFT / 2) / rate)
        if not time_parts:
            return [series("audio.loudness", loudness, hop_s, unit="dBFS"),
                    unavailable("audio.onset", hop_s, "audio too short"),
                    unavailable("audio.voice", hop_s, "audio too short")]  # fmt: skip
        times = np.concatenate(time_parts)
        onset = _bin_frames(np.concatenate(flux_parts), times, hop_s, n_bins, "max")
        voice_energy = _bin_frames(np.concatenate(voice_parts), times, hop_s, n_bins, "mean")

        # Voice excitement only counts while someone is talking: without the speech
        # gate, game music in the 300-3000 Hz band would look like yelling.
        speech = np.zeros(n_bins, dtype=bool)
        transcript = inputs.transcript
        if transcript is not None:
            for seg_ in transcript.segments:
                speech[inputs.bin_of(seg_.start) : inputs.bin_of(seg_.end) + 1] = True
        if speech.any():
            floor = float(np.percentile(voice_energy[speech], 10))
            # The floor is only filler for plotting. ``active`` tells detection to
            # baseline against speech bins alone: otherwise, in stretches where the
            # streamer talks less, the floor became the rolling median and any speech
            # at all scored as yelling (measured: p95 z 0.9 -> 4.7 when speech
            # coverage fell from 65 % to 48 %, pulling every pick into that stretch).
            voice_series = series(
                "audio.voice",
                np.where(speech, voice_energy, floor),
                hop_s,
                unit="log-mag",
                active=mask_to_ranges(speech, hop_s),
            )
        else:
            voice_series = unavailable("audio.voice", hop_s, "no speech in transcript")
        return [
            series("audio.loudness", loudness, hop_s, unit="dBFS"),
            series("audio.onset", onset, hop_s, unit="flux"),
            voice_series,
        ]
