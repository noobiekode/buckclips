"""The ``transcribe`` stage: chunked, checkpointed speech-to-text."""

from __future__ import annotations

import hashlib
import json

from pydantic import BaseModel, ConfigDict

from buckclips.models import MediaFiles, Segment, Transcript
from buckclips.pipeline import Stage, StageContext, read_model, write_model
from buckclips.transcribe.audio import load_wav, plan_chunks, to_float
from buckclips.transcribe.backends import create_backend
from buckclips.transcribe.postprocess import clean_segments, offset_segment

TRANSCRIPT_JSON = "transcript.json"
CHUNK_DIR = "transcribe/chunks"


class _Checkpoint(BaseModel):
    """One finished chunk, already cleaned and on the source timeline."""

    model_config = ConfigDict(extra="forbid")

    key: str
    language: str | None
    segments: list[Segment]
    dropped: int


def _chunk_key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:24]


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

    segments: list[Segment] = []
    dropped = 0
    detected: str | None = language
    for chunk in chunks:
        ctx.progress(chunk.start / duration, f"transcribing {chunk.index + 1}/{len(chunks)}")
        # After the first chunk with speech, pin its language: per-chunk detection
        # flips on music-only or loud-gameplay chunks.
        key = _chunk_key(backend.name, backend.model, detected, chunk.start, chunk.end, audio_id)
        ckpt_path = ws.path(f"{CHUNK_DIR}/{chunk.index:04d}.json")
        ckpt: _Checkpoint | None = None
        if ckpt_path.exists():
            try:
                candidate = read_model(ckpt_path, _Checkpoint)
                ckpt = candidate if candidate.key == key else None
            except ValueError:
                ckpt = None
        if ckpt is None:
            a, b = int(chunk.start * rate), int(chunk.end * rate)
            result = backend.transcribe(to_float(samples[a:b]), detected)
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
