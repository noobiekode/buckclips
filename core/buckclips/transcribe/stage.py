"""The ``transcribe`` stage: chunked, checkpointed speech-to-text."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict

from buckclips.models import MediaFiles, Segment, Transcript
from buckclips.pipeline import Stage, StageContext, read_model, write_model
from buckclips.pipeline.io import write_json_atomic
from buckclips.transcribe.audio import FloatArray, load_wav, plan_chunks, to_float
from buckclips.transcribe.backends import LanguageProbs, TranscriptionBackend, create_backend
from buckclips.transcribe.postprocess import clean_segments, offset_segment
from buckclips.transcribe.vad import detect_speech, mute_outside, vad_available

TRANSCRIPT_JSON = "transcript.json"
CHUNK_DIR = "transcribe/chunks"
LANGUAGE_JSON = "transcribe/language.json"

# Language is decided from windows spread over the stream. Detecting from the
# opening seconds alone mislabelled a Hindi stream as English, and pinning that made
# Whisper *translate* 2.5 hours of Hindi into invented English.
VOTE_WINDOWS = 15
VOTE_WINDOW_S = 30.0
MIN_VOTE_DURATION_S = 300.0
# Whisper under-detects code-switched speech: clearly Hindi Hinglish scored
# en=0.74/hi=0.19, and English game dialogue (GTA) scored en=0.99. A genuinely
# English streamer scores ~0.00 for other languages, so a non-English language that
# reaches this probability in a quarter of the windows is the streamer's language.
CODE_SWITCH_PROB = 0.15


class _Checkpoint(BaseModel):
    """One finished chunk, already cleaned and on the source timeline."""

    model_config = ConfigDict(extra="forbid")

    key: str
    language: str | None
    segments: list[Segment]
    dropped: int


def _chunk_key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:24]


def pick_language(rows: list[LanguageProbs]) -> str | None:
    """The stream's language from per-window language probabilities.

    The highest total probability wins, except that English yields to the runner-up
    when the runner-up reaches ``CODE_SWITCH_PROB`` in at least a quarter of the
    windows (and at least two). For code-switched speech (Hinglish, Taglish,
    Spanglish) that is the right call: forcing English makes Whisper translate the
    other language, while forcing the other language only spells the English words
    in its script.
    """
    rows = [r for r in rows if r]
    if not rows:
        return None
    totals: Counter[str] = Counter()
    for row in rows:
        totals.update(row)
    ranked = [lang for lang, _ in totals.most_common()]
    if ranked[0] != "en" or len(ranked) < 2:
        return ranked[0]
    runner_up = ranked[1]
    strong = sum(r.get(runner_up, 0.0) >= CODE_SWITCH_PROB for r in rows)
    return runner_up if strong >= max(2, math.ceil(len(rows) / 4)) else "en"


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


def _window_probs(backend: TranscriptionBackend, audio: FloatArray) -> LanguageProbs:
    probe = getattr(backend, "language_probs", None)
    if callable(probe):
        return dict(probe(audio))
    # Backends without probabilities (hosted APIs, plugins): one vote per window.
    result = backend.transcribe(audio, None)
    kept, _ = clean_segments(result.segments, VOTE_WINDOW_S)
    words = sum(len(s.text.split()) for s in kept)
    return {result.language: 1.0} if result.language and words >= 5 else {}


def _vote_language(
    backend: TranscriptionBackend,
    samples: npt.NDArray[np.int16],
    rate: int,
    use_vad: bool,
) -> tuple[str | None, list[LanguageProbs]]:
    rows: list[LanguageProbs] = []
    for start in vote_windows(len(samples) / rate):
        audio = _audio(samples, rate, start, start + VOTE_WINDOW_S)
        spans = detect_speech(audio) if use_vad else None
        if spans is not None:
            if sum(s.end - s.start for s in spans) < 5:
                continue  # mostly game audio or music: not a useful sample
            audio = mute_outside(audio, spans)
        rows.append(_window_probs(backend, audio))
    return pick_language(rows), rows


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    cfg = ctx.settings.transcribe
    media = read_model(ws.path("media.json"), MediaFiles)
    audio_path = ws.path(media.audio)
    samples, rate = load_wav(audio_path)
    duration = len(samples) / rate
    chunks = plan_chunks(samples, rate, target_s=cfg.chunk_minutes * 60)

    backend = create_backend(cfg)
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

    if language is None and duration >= MIN_VOTE_DURATION_S:
        ctx.progress(0.0, "detecting language")
        language, rows = _vote_language(backend, samples, rate, use_vad)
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
            if spans is not None:
                audio = mute_outside(audio, spans)
            result = backend.transcribe(audio, detected)
            cleaned, n_dropped = clean_segments(result.segments, chunk.end - chunk.start)
            ckpt = _Checkpoint(
                key=key,
                language=result.language or detected,
                segments=[offset_segment(s, chunk.start) for s in cleaned],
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
