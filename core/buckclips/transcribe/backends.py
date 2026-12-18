"""Speech-to-text backends behind one small interface.

Every backend takes float32 16 kHz mono audio (one chunk) and returns segments with
word timings relative to the chunk start. Third-party backends register under the
``buckclips.transcribers`` entry-point group.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import platform
import sys
import tempfile
import wave
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np

from buckclips.config import TranscribeSettings
from buckclips.models.transcript import Segment, Word
from buckclips.transcribe.audio import FloatArray
from buckclips.transcribe.postprocess import whisper_compression_threshold

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "buckclips.transcribers"
SAMPLE_RATE = 16_000


class BackendUnavailableError(RuntimeError):
    """The backend's dependency or credentials are missing. ``hint`` says how to fix."""

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(f"{message} ({hint})")
        self.hint = hint


#: Whisper's usual retry temperatures for a badly decoded stretch.
TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)


@dataclass
class ChunkResult:
    language: str | None
    segments: list[Segment]


LanguageProbs = dict[str, float]


@runtime_checkable
class TranscriptionBackend(Protocol):
    name: str
    model: str

    def transcribe(self, audio: FloatArray, language: str | None) -> ChunkResult:
        """Transcribe one chunk. Times are relative to the chunk start."""
        ...


def _f(value: Any) -> float | None:
    return None if value is None else float(value)


def _segments_from_dicts(raw_segments: list[dict[str, Any]]) -> list[Segment]:
    out = []
    for seg in raw_segments:
        words = [
            Word(
                start=max(0.0, float(w["start"])),
                end=max(0.0, float(w["end"])),
                text=str(w.get("word", w.get("text", ""))),
                prob=_f(w.get("probability")),
            )
            for w in seg.get("words") or []
        ]
        out.append(
            Segment(
                start=max(0.0, float(seg["start"])),
                end=max(0.0, float(seg["end"])),
                text=str(seg.get("text", "")),
                words=words,
                no_speech_prob=_f(seg.get("no_speech_prob")),
                avg_logprob=_f(seg.get("avg_logprob")),
                compression_ratio=_f(seg.get("compression_ratio")),
            )
        )
    return out


def hf_model_cached(repo: str) -> bool:
    """Whether a Hugging Face model repo is already in the local cache (no network)."""
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(repo, local_files_only=True)
    except Exception:
        return False
    return True


class MlxWhisperBackend:
    """Whisper on Apple Silicon via MLX (Metal GPU)."""

    name = "mlx"

    def __init__(self, settings: TranscribeSettings) -> None:
        if importlib.util.find_spec("mlx_whisper") is None:
            raise BackendUnavailableError(
                "mlx-whisper is not installed", "run `uv sync` on an Apple Silicon Mac"
            )
        # Model downloads print tqdm bars straight to the terminal, garbling our
        # progress display; the first-run download is reported by our stage instead.
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        self.model = settings.mlx_model
        # Apple Silicon's GPU handles the retries well enough: "auto" keeps them.
        self.temperature = TEMPERATURES if settings.retries is not False else (0.0,)

    def needs_download(self) -> bool:
        """True when the model must be downloaded first (first run, ~1.6 GB for turbo)."""
        return (
            "/" in self.model and not Path(self.model).exists() and not hf_model_cached(self.model)
        )

    def prepare(self) -> None:
        """Download the model now, so the wait happens under a clear progress message."""
        from huggingface_hub import snapshot_download

        snapshot_download(self.model)

    def transcribe(self, audio: FloatArray, language: str | None) -> ChunkResult:
        import mlx_whisper

        result = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self.model,
            language=language,
            word_timestamps=True,
            # Conditioning on previous text makes Whisper loop on hallucinations
            # through long music/game-only stretches; independence is safer.
            condition_on_previous_text=False,
            # Skip phantom words inside long silences (requires word timestamps).
            hallucination_silence_threshold=2.0,
            compression_ratio_threshold=whisper_compression_threshold(language),
            temperature=self.temperature,
            verbose=None,
        )
        return ChunkResult(result.get("language"), _segments_from_dicts(result["segments"]))

    def language_probs(self, audio: FloatArray) -> LanguageProbs:
        """Whisper's language probabilities for the first 30 s of ``audio``.

        One encoder pass and no decoding, so sampling many windows is cheap. Optional
        for backends; the stage falls back to ``transcribe(audio, None).language``.
        """
        import mlx.core as mx
        from mlx_whisper.audio import N_SAMPLES, log_mel_spectrogram, pad_or_trim
        from mlx_whisper.decoding import detect_language
        from mlx_whisper.tokenizer import get_tokenizer
        from mlx_whisper.transcribe import ModelHolder

        model = ModelHolder.get_model(self.model, mx.float16)
        tokenizer = get_tokenizer(model.is_multilingual, num_languages=model.num_languages)
        mel = log_mel_spectrogram(pad_or_trim(audio, N_SAMPLES), n_mels=model.dims.n_mels)
        _, probs = detect_language(model, mx.array(mel)[None].astype(mx.float16), tokenizer)
        row = probs[0] if isinstance(probs, list) else probs
        return {str(k): float(v) for k, v in row.items()}


def faster_whisper_device(setting: str) -> str:
    """``setting`` with "auto" resolved: "cuda" when CTranslate2 sees a GPU, else "cpu"."""
    if setting != "auto":
        return setting
    try:
        import ctranslate2

        return "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    except Exception:  # an odd CUDA install must not stop transcription
        return "cpu"


class FasterWhisperBackend:
    """Whisper via CTranslate2 on NVIDIA GPUs or CPU."""

    name = "faster-whisper"

    def __init__(self, settings: TranscribeSettings) -> None:
        if importlib.util.find_spec("faster_whisper") is None:
            raise BackendUnavailableError(
                "faster-whisper is not installed", "uv sync --extra cuda  (or --extra cpu)"
            )
        from faster_whisper import WhisperModel

        self.model = settings.faster_whisper_model
        self.device = faster_whisper_device(settings.faster_whisper_device)
        retries = settings.retries
        if retries == "auto":
            # On a CPU the retries cost far more than the few words they find
            # (3 minutes of game audio: 311 s with them, 118 s without).
            retries = self.device != "cpu"
        self.temperature = list(TEMPERATURES) if retries else [0.0]
        self._model = WhisperModel(
            self.model,
            device=self.device,
            compute_type=settings.faster_whisper_compute_type,
        )

    def transcribe(self, audio: FloatArray, language: str | None) -> ChunkResult:
        segments, info = self._model.transcribe(
            audio,
            language=language,
            word_timestamps=True,
            vad_filter=True,  # Silero VAD: skips game-audio-only stretches
            condition_on_previous_text=False,
            compression_ratio_threshold=whisper_compression_threshold(language),
            temperature=self.temperature,
            beam_size=5,
        )
        raw = [
            {
                "start": s.start,
                "end": s.end,
                "text": s.text,
                "no_speech_prob": s.no_speech_prob,
                "avg_logprob": s.avg_logprob,
                "compression_ratio": s.compression_ratio,
                "words": [
                    {"start": w.start, "end": w.end, "word": w.word, "probability": w.probability}
                    for w in (s.words or [])
                ],
            }
            for s in segments
        ]
        return ChunkResult(info.language, _segments_from_dicts(raw))

    def language_probs(self, audio: FloatArray) -> LanguageProbs:
        """Whisper's language probabilities for the first 30 s of ``audio``."""
        _, _, all_probs = self._model.detect_language(audio)
        return {str(lang): float(p) for lang, p in all_probs}


class ApiBackend:
    """Hosted Whisper-compatible APIs through LiteLLM (Groq, OpenAI, …)."""

    name = "api"

    def __init__(self, settings: TranscribeSettings) -> None:
        from buckclips.providers import provider_ready

        self.model = settings.api_model
        ok, missing = provider_ready(self.model)
        if not ok:
            raise BackendUnavailableError(
                f"no local transcription backend and no key for {self.model}",
                f"set {', '.join(missing) or 'the provider key'} in .env, or install a local "
                "backend (`uv sync` on Apple Silicon, `uv sync --extra cuda` / `--extra cpu` "
                "elsewhere)",
            )

    def transcribe(self, audio: FloatArray, language: str | None) -> ChunkResult:
        import litellm

        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chunk.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(SAMPLE_RATE)
                wav.writeframes(pcm)
            kwargs: dict[str, Any] = {
                "model": self.model,
                "response_format": "verbose_json",
                "timestamp_granularities": ["word", "segment"],
                "drop_params": True,
            }
            if language:
                kwargs["language"] = language
            with path.open("rb") as fh:
                response = litellm.transcription(file=fh, **kwargs)
        data = response.model_dump() if hasattr(response, "model_dump") else dict(response)
        segments = data.get("segments") or []
        words = data.get("words") or []
        # APIs return words at top level; attach each to the segment containing it.
        for seg in segments:
            seg["words"] = [
                w for w in words if seg["start"] - 0.01 <= w["start"] < seg["end"] + 0.01
            ]
        return ChunkResult(data.get("language"), _segments_from_dicts(segments))


BUILTIN: dict[str, type[MlxWhisperBackend] | type[FasterWhisperBackend] | type[ApiBackend]] = {
    "mlx": MlxWhisperBackend,
    "faster-whisper": FasterWhisperBackend,
    "api": ApiBackend,
}


def _plugin(name: str) -> type | None:
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.name == name:
            loaded = ep.load()
            return loaded if isinstance(loaded, type) else None
    return None


def auto_backend_name() -> str:
    """Best local backend for this machine, else the hosted API."""
    if sys.platform == "darwin" and platform.machine() == "arm64":
        if importlib.util.find_spec("mlx_whisper"):
            return "mlx"
    if importlib.util.find_spec("faster_whisper"):
        return "faster-whisper"
    return "api"


def create_backend(settings: TranscribeSettings) -> TranscriptionBackend:
    """Instantiate the configured backend.

    Raises:
        BackendUnavailableError: Its dependency is missing.
        ValueError: Unknown backend name.
    """
    name = auto_backend_name() if settings.backend == "auto" else settings.backend
    cls: type | None = BUILTIN.get(name) or _plugin(name)
    if cls is None:
        raise ValueError(f"unknown transcription backend '{name}'")
    backend = cls(settings)
    if not isinstance(backend, TranscriptionBackend):
        raise TypeError(f"backend '{name}' does not implement TranscriptionBackend")
    return backend
