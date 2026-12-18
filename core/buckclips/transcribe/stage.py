"""The ``transcribe`` stage: chunked, checkpointed speech-to-text."""

from __future__ import annotations

import hashlib
import json
import math
import threading
from collections import Counter

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict

from buckclips.config import TranscribeSettings
from buckclips.models import ChatLog, MediaFiles, Segment, SourceInfo, Transcript
from buckclips.pipeline import Stage, StageContext, Workspace, read_model, write_model
from buckclips.pipeline.io import write_json_atomic
from buckclips.transcribe.audio import FloatArray, load_wav, plan_chunks, to_float
from buckclips.transcribe.backends import LanguageProbs, TranscriptionBackend, create_backend
from buckclips.transcribe.hints import HINT_MIN_PROB, language_hint
from buckclips.transcribe.postprocess import clean_segments, offset_segment
from buckclips.transcribe.vad import (
    detect_speech,
    mute_outside,
    speech_regions,
    vad_available,
)

TRANSCRIPT_JSON = "transcript.json"
CHUNK_DIR = "transcribe/chunks"
LANGUAGE_JSON = "transcribe/language.json"

# Language is decided from windows spread over the stream. Detecting from the
# opening seconds alone mislabelled a Hindi stream as English, and pinning that made
# Whisper *translate* 2.5 hours of Hindi into invented English.
VOTE_WINDOWS = 15
VOTE_WINDOW_S = 30.0
MIN_VOTE_DURATION_S = 300.0


class _Checkpoint(BaseModel):
    """One finished chunk, already cleaned and on the source timeline."""

    model_config = ConfigDict(extra="forbid")

    key: str
    language: str | None
    segments: list[Segment]
    dropped: int


def _chunk_key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:24]


def pick_language(
    rows: list[LanguageProbs],
    *,
    min_prob: float = 0.15,
    min_window_fraction: float = 0.25,
    hint: str | None = None,
) -> str | None:
    """The stream's language from per-window language probabilities.

    English only wins when no other language is clearly present. Whisper
    under-detects code-switched speech (clearly Hindi Hinglish scored en=0.74,
    hi=0.19), and English game dialogue, trailers and intros swamp whole windows
    (en=0.99), while a genuinely English streamer scores ~0.00 for other languages.
    So any non-English language reaching ``min_prob`` in at least
    ``min_window_fraction`` of the windows (and at least two) is preferred; among
    several, the highest total wins. Forcing that language on mixed speech only
    spells the English words in its script, while forcing English translates.

    A ``hint`` (the platform's language tag, or a chat written in Hindi; see
    ``hints.py``) only needs ``HINT_MIN_PROB`` in those windows: Whisper scored a
    Hindi BGMI stream hi <= 0.14 in every window, under the usual bar.

    Args:
        rows: One ``{language: probability}`` dict per sampled window.
        min_prob: Probability that counts as "clearly present" in a window.
        min_window_fraction: Share of windows a language must be clearly present in.
        hint: A language the stream itself suggests, or None.

    Returns:
        A language code, or ``None`` if no window produced probabilities.
    """
    rows = [r for r in rows if r]
    if not rows:
        return None
    totals: Counter[str] = Counter()
    for row in rows:
        totals.update(row)
    needed = max(2, math.ceil(len(rows) * min_window_fraction))
    if hint and hint != "en" and sum(r.get(hint, 0.0) >= HINT_MIN_PROB for r in rows) >= needed:
        return hint
    present = [
        lang
        for lang in totals
        if lang != "en" and sum(r.get(lang, 0.0) >= min_prob for r in rows) >= needed
    ]
    if present:
        return max(present, key=lambda lang: totals[lang])
    return totals.most_common(1)[0][0]


def vote_windows(duration: float, n: int = VOTE_WINDOWS) -> list[float]:
    """Start times of ``n`` evenly spread windows, avoiding the first and last 5 %.

    Stream openings (music, "starting soon") and endings (outros) are the least
    representative audio.
    """
    lo, hi = duration * 0.05, duration * 0.95 - VOTE_WINDOW_S
    if hi <= lo:
        return [0.0]
    return [lo + (hi - lo) * (i + 0.5) / n for i in range(n)]


def _audio(samples: npt.NDArray[np.int16], rate: int, start: float, end: float) -> FloatArray:
    return to_float(samples[int(start * rate) : int(end * rate)])


# One model call at a time per process. Live clipping transcribes drafts and windows
# from two threads; the local models (MLX on the GPU) aren't meant to be driven
# concurrently, and holding the lock per chunk lets a short draft slip in between a
# window's chunks instead of waiting for the whole window.
MODEL_LOCK = threading.Lock()


def _window_probs(backend: TranscriptionBackend, audio: FloatArray) -> LanguageProbs:
    probe = getattr(backend, "language_probs", None)
    if callable(probe):
        with MODEL_LOCK:
            return dict(probe(audio))
    # Backends without probabilities (hosted APIs, plugins): one vote per window.
    with MODEL_LOCK:
        result = backend.transcribe(audio, None)
    kept, _ = clean_segments(result.segments, VOTE_WINDOW_S)
    words = sum(len(s.text.split()) for s in kept)
    return {result.language: 1.0} if result.language and words >= 5 else {}


def _vote_language(
    backend: TranscriptionBackend,
    samples: npt.NDArray[np.int16],
    rate: int,
    use_vad: bool,
    cfg: TranscribeSettings,
    hint: str | None = None,
    windows: int = VOTE_WINDOWS,
) -> tuple[str | None, list[LanguageProbs]]:
    rows: list[LanguageProbs] = []
    for start in vote_windows(len(samples) / rate, windows):
        audio = _audio(samples, rate, start, start + VOTE_WINDOW_S)
        spans = detect_speech(audio) if use_vad else None
        if spans is not None:
            if sum(s.end - s.start for s in spans) < 5:
                continue  # mostly game audio or music: not a useful sample
            audio = mute_outside(audio, spans)
        rows.append(_window_probs(backend, audio))
    language = pick_language(
        rows, min_prob=cfg.language_min_prob, min_window_fraction=cfg.language_min_windows,
        hint=hint,
    )  # fmt: skip
    return language, rows


def _mismatch(hint: str) -> str:
    """The note when the stream suggests a language the audio didn't confirm."""
    return (
        f"the chat or the platform suggests the stream is in '{hint}', but the speech "
        f"didn't sound like it; if it is, use --language {hint} (game sound can hide "
        "the language from detection)"
    )


def _stream_hint(ws: Workspace) -> str | None:
    """The language the stream suggests (platform tag, chat), from the project's files.

    These files aren't inputs of the stage's cache key on purpose: adding them would
    transcribe every existing project again. A new run reads them; a cached
    transcript stays as it is.
    """
    platform = None
    spath, cpath = ws.path("source.json"), ws.path("chat.json")
    if spath.exists():
        platform = read_model(spath, SourceInfo).language
    messages = read_model(cpath, ChatLog).messages if cpath.exists() else []
    return language_hint(platform, messages)


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    cfg = ctx.settings.transcribe
    media = read_model(ws.path("media.json"), MediaFiles)
    audio_path = ws.path(media.audio)
    samples, rate = load_wav(audio_path)
    duration = len(samples) / rate
    chunks = plan_chunks(samples, rate, target_s=cfg.chunk_minutes * 60)

    backend = create_backend(cfg)
    needs = getattr(backend, "needs_download", None)
    if callable(needs) and needs():
        # A first run downloads the speech model (about 1.6 GB for Whisper turbo); on
        # a slow connection that's many minutes, which must not look like a freeze.
        ctx.progress(None, "downloading the speech model (~1.6 GB, first run only)")
        backend.prepare()  # type: ignore[attr-defined]
    stat = audio_path.stat()
    audio_id = f"{stat.st_size}:{stat.st_mtime_ns}"
    language = cfg.forced_language()
    use_vad = cfg.vad and backend.name == "mlx"  # faster-whisper runs its own VAD
    if use_vad and not vad_available():
        use_vad = False
        ctx.warn(
            "voice activity detection unavailable (silero-vad not installed): game-audio "
            "stretches are transcribed too, which is slower and can add junk lines"
        )

    hint = _stream_hint(ws) if language is None else None
    if language is None and hint and hint != "en" and duration < MIN_VOTE_DURATION_S:
        # Too short for the full vote (live windows, short clips): check the clued
        # language is in the audio at all, in a few windows, before trusting it.
        n = max(1, min(3, int(duration // VOTE_WINDOW_S)))
        _, rows = _vote_language(backend, samples, rate, use_vad, cfg, hint, n)
        if any(r.get(hint, 0.0) >= HINT_MIN_PROB for r in rows):
            language = hint
            ctx.warn(f"language: {hint} (the chat or the platform suggests it and the audio "
                     "agrees); pass --language to pin another one")  # fmt: skip
        else:
            ctx.warn(_mismatch(hint))
    if language is None and duration >= MIN_VOTE_DURATION_S:
        ctx.progress(0.0, "detecting language")
        language, rows = _vote_language(backend, samples, rate, use_vad, cfg, hint)
        if hint and language and hint != language and hint != "en":
            ctx.warn(_mismatch(hint))
        top3 = [dict(sorted(r.items(), key=lambda kv: -kv[1])[:3]) for r in rows]
        write_json_atomic(ws.path(LANGUAGE_JSON), {"chosen": language, "windows": top3})
        if language is None:
            ctx.warn("couldn't detect the spoken language; pass --language to pin it")
        else:
            ctx.warn(
                f"detected language: {language} (from {len(rows)} samples); if that's "
                "wrong, re-run with --language <code>, e.g. --language hi"
            )

    segments: list[Segment] = []
    dropped = 0
    detected: str | None = language
    for chunk in chunks:
        ctx.progress(chunk.start / duration, f"transcribing {chunk.index + 1}/{len(chunks)}")
        # Once known, the language is pinned: per-chunk detection flips on music-only
        # or loud-gameplay chunks. Short sources take it from their first speech.
        key = _chunk_key(
            backend.name, backend.model, detected, use_vad, chunk.start, chunk.end, audio_id
        )
        ckpt_path = ws.path(f"{CHUNK_DIR}/{chunk.index:04d}.json")
        ckpt: _Checkpoint | None = None
        if ckpt_path.exists():
            try:
                candidate = read_model(ckpt_path, _Checkpoint)
                ckpt = candidate if candidate.key == key else None
            except ValueError:
                ckpt = None
        if ckpt is None:
            audio = _audio(samples, rate, chunk.start, chunk.end)
            spans = detect_speech(audio) if use_vad else None
            # (offset in the chunk, audio): the whole chunk, or only its speech regions.
            pieces: list[tuple[float, FloatArray]] = [(0.0, audio)]
            if spans is not None:
                audio = mute_outside(audio, spans)
                regions = speech_regions(spans, total_s=len(audio) / rate)
                pieces = [(r.start, audio[int(r.start * rate) : int(r.end * rate)])
                          for r in regions]  # fmt: skip
            chunk_segments: list[Segment] = []
            chunk_language: str | None = None
            n_dropped = 0
            for offset, piece in pieces:
                with MODEL_LOCK:
                    result = backend.transcribe(piece, detected)
                cleaned, dropped_here = clean_segments(result.segments, len(piece) / rate)
                chunk_segments += [offset_segment(s, chunk.start + offset) for s in cleaned]
                chunk_language = chunk_language or result.language
                n_dropped += dropped_here
            ckpt = _Checkpoint(
                key=key,
                language=chunk_language or detected,
                segments=chunk_segments,
                dropped=n_dropped,
            )
            write_model(ckpt_path, ckpt)
        segments.extend(ckpt.segments)
        dropped += ckpt.dropped
        if detected is None and ckpt.segments:
            detected = ckpt.language

    if not segments:
        ctx.warn("no speech detected; highlights will rely on audio, video and chat signals")
    write_model(
        ws.path(TRANSCRIPT_JSON),
        Transcript.new(
            language=detected,
            backend=backend.name,
            model=backend.model,
            duration=duration,
            segments=segments,
            dropped_segments=dropped,
        ),
    )


TRANSCRIBE = Stage(
    name="transcribe",
    run=_run,
    inputs=("media.json", "media/audio.wav"),
    outputs=(TRANSCRIPT_JSON,),
    config_sections=("transcribe",),
)
