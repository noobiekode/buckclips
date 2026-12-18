from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest

from buckclips.config import Settings, TranscribeSettings, load_settings
from buckclips.media import find_tools
from buckclips.models import MediaFiles, Segment, Transcript, Word
from buckclips.pipeline import Workspace, read_model, run_pipeline, write_model
from buckclips.transcribe import TRANSCRIBE, ChunkResult
from buckclips.transcribe import backends as backends_mod
from buckclips.transcribe.audio import load_wav, plan_chunks
from buckclips.transcribe.postprocess import (
    clean_segments,
    collapse_repeats,
    is_hallucination,
    repair_words,
)

RATE = 16000


def _write_wav(path: Path, samples: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.astype("<i2").tobytes())


def test_plan_chunks_cuts_at_silence(tmp_path: Path) -> None:
    # 25 s of loud noise with a silent gap at 9.0-9.5 s; target 10 s, search ±2 s.
    rng = np.random.default_rng(0)
    audio = (rng.standard_normal(25 * RATE) * 8000).astype(np.int16)
    audio[int(9.0 * RATE) : int(9.5 * RATE)] = 0
    path = tmp_path / "a.wav"
    _write_wav(path, audio)
    samples, rate = load_wav(path)
    chunks = plan_chunks(samples, rate, target_s=10, search_s=2)
    assert 9.0 <= chunks[0].end <= 9.5
    assert chunks[-1].end == pytest.approx(25)
    assert all(a.end == b.start for a, b in itertools.pairwise(chunks))


def test_short_audio_is_one_chunk() -> None:
    chunks = plan_chunks(np.zeros(5 * RATE, dtype=np.int16), RATE, target_s=10)
    assert len(chunks) == 1


def test_hallucination_rules() -> None:
    assert is_hallucination(Segment(start=0, end=2, text="x", no_speech_prob=0.9, avg_logprob=-1.5))
    # Decoder loops are caught in any script; real repetitive-ish speech isn't.
    assert is_hallucination(Segment(start=0, end=9, text="वो " + "दो " * 45))
    assert is_hallucination(Segment(start=0, end=9, text="no " * 40))
    hindi = "अब भी देख सकते हैं और हाँ भाई सीधी सी बात है भाई सुनो दोस्तों अगर तुम्हें स्ट्रीम देखनी है"
    # Whisper's byte-based ratio flags normal Devanagari; ours must not.
    assert not is_hallucination(Segment(start=0, end=9, text=hindi, compression_ratio=3.6))
    assert is_hallucination(
        Segment(start=0, end=1.5, text="Thank you for watching!", no_speech_prob=0.5)
    )
    # Same phrase spoken confidently is real speech
    assert not is_hallucination(
        Segment(start=0, end=1.5, text="Thank you for watching!", no_speech_prob=0.01,
                avg_logprob=-0.2)
    )  # fmt: skip


def test_collapse_repeats() -> None:
    segs = [Segment(start=i, end=i + 1, text="let's go") for i in range(5)]
    assert len(collapse_repeats(segs)) == 2


def test_repair_words_fixes_zero_length_and_order() -> None:
    words = [
        Word(start=1.0, end=1.0, text=" a"),
        Word(start=0.9, end=1.2, text=" b"),  # starts before previous ends
        Word(start=1.5, end=9.0, text=" c"),  # runs past segment end
    ]
    fixed = repair_words(words, 1.0, 2.0)
    assert fixed[0].end > fixed[0].start
    assert fixed[1].start >= fixed[0].end
    assert fixed[2].end == 2.0


class _FakeBackend:
    name = "fake"
    model = "fake-1"
    calls: ClassVar[list[int]] = []

    def __init__(self, settings: TranscribeSettings) -> None:
        pass

    def transcribe(self, audio: np.ndarray, language: str | None) -> ChunkResult:
        self.calls.append(len(audio))
        secs = len(audio) / RATE
        return ChunkResult(
            "en",
            [
                Segment(start=0.5, end=1.5, text=" hello there",
                        words=[Word(start=0.5, end=1.0, text=" hello"),
                               Word(start=1.0, end=1.5, text=" there")]),
                Segment(start=secs - 1, end=secs + 5, text=" tail"),  # overruns chunk
            ],
        )  # fmt: skip


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    s = load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)
    s.transcribe.backend = "fake"
    s.transcribe.chunk_minutes = 0.25  # 15 s chunks
    monkeypatch.setitem(backends_mod.BUILTIN, "fake", _FakeBackend)
    _FakeBackend.calls = []
    return s


def _workspace_with_audio(tmp_path: Path, seconds: int) -> Workspace:
    ws = Workspace.open_or_create(tmp_path / "p")
    ws.path("media").mkdir()
    _write_wav(ws.path("media/audio.wav"), np.zeros(seconds * RATE, dtype=np.int16))
    write_model(ws.path("media.json"), MediaFiles.new(audio="media/audio.wav"))
    return ws


def test_stage_offsets_chunks_and_checkpoints(tmp_path: Path, settings: Settings) -> None:
    ws = _workspace_with_audio(tmp_path, 40)
    run_pipeline(ws, settings, [TRANSCRIBE])
    t = read_model(ws.path("transcript.json"), Transcript)
    starts = [s.start for s in t.segments if s.text.strip() == "hello there"]
    assert len(starts) == len(_FakeBackend.calls) >= 2
    assert starts[1] > 10  # second chunk shifted onto the source timeline
    assert all(s.end <= t.duration + 1e-6 for s in t.segments)
    assert t.language == "en"

    # forcing a re-run reuses every chunk checkpoint: no backend calls
    calls_before = len(_FakeBackend.calls)
    run_pipeline(ws, settings, [TRANSCRIBE], force=["transcribe"])
    assert len(_FakeBackend.calls) == calls_before


def test_clean_segments_counts_drops() -> None:
    segs = [
        Segment(start=0, end=1, text=" real"),
        Segment(start=1, end=2, text=" x", no_speech_prob=0.95, avg_logprob=-2),
        Segment(start=2, end=3, text="   "),
    ]
    kept, dropped = clean_segments(segs, 10)
    assert [s.text for s in kept] == [" real"] and dropped == 2


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "darwin" or shutil.which("say") is None, reason="macOS say")
def test_mlx_whisper_real_speech(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Real transcription of macOS TTS speech with a tiny MLX model."""
    pytest.importorskip("mlx_whisper")
    monkeypatch.chdir(tmp_path)
    aiff = tmp_path / "speech.aiff"
    subprocess.run(["say", "-o", str(aiff), "No way! That was an insane clutch."], check=True)
    ws = Workspace.open_or_create(tmp_path / "p")
    ws.path("media").mkdir()
    # The ffmpeg buckclips itself would use, not whichever is first on PATH.
    subprocess.run(
        [str(find_tools().ffmpeg), "-v", "error", "-i", str(aiff), "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", str(ws.path("media/audio.wav"))],
        check=True,
    )  # fmt: skip
    write_model(ws.path("media.json"), MediaFiles.new(audio="media/audio.wav"))
    model = os.environ.get("BUCKCLIPS_TEST_MLX_MODEL", "mlx-community/whisper-tiny")
    s = load_settings(
        overrides={"transcribe": {"backend": "mlx", "mlx_model": model}},
        user_config=tmp_path / "x",
        environ={},
        load_dotenv_file=False,
    )
    run_pipeline(ws, s, [TRANSCRIBE])
    t = read_model(ws.path("transcript.json"), Transcript)
    text = t.text().lower()
    assert "clutch" in text or "insane" in text
    assert t.words() and all(w.end >= w.start for w in t.words())


def test_first_run_model_download_is_announced(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 1.6 GB first-run download took 9 minutes with nothing on screen."""
    from buckclips.pipeline.events import ProgressEvent

    prepared: list[bool] = []

    class Downloading(_FakeBackend):
        def needs_download(self) -> bool:
            return True

        def prepare(self) -> None:
            prepared.append(True)

    monkeypatch.setitem(backends_mod.BUILTIN, "fake", Downloading)
    events: list[ProgressEvent] = []
    ws = _workspace_with_audio(tmp_path, 20)
    run_pipeline(ws, settings, [TRANSCRIBE], progress=events.append)
    assert prepared == [True]
    assert any("downloading the speech model" in e.message for e in events)


def test_only_speech_regions_reach_whisper(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from buckclips.transcribe import stage as stage_mod
    from buckclips.transcribe.vad import SpeechSpan

    class _MlxLike(_FakeBackend):
        name = "mlx"

    monkeypatch.setitem(backends_mod.BUILTIN, "fake", _MlxLike)
    monkeypatch.setattr(stage_mod, "vad_available", lambda: True)
    seen: list[int] = []

    def fake_vad(audio: np.ndarray) -> list[SpeechSpan]:
        seen.append(len(audio))
        # speech 2-4 s into the first chunk; game audio only in the others
        return [SpeechSpan(2.0, 4.0)] if len(seen) == 1 else [SpeechSpan(1.0, 1.5)]

    monkeypatch.setattr(stage_mod, "detect_speech", fake_vad)
    ws = _workspace_with_audio(tmp_path, 40)
    run_pipeline(ws, settings, [TRANSCRIBE])
    # One Whisper call, on 1-5 s of the first chunk (speech padded by 1 s); the
    # chunks with only 0.5 s of "speech" are skipped.
    assert len(_FakeBackend.calls) == 1 and _FakeBackend.calls[0] == 4 * RATE
    t = read_model(ws.path("transcript.json"), Transcript)
    hello = next(s for s in t.segments if s.text.strip() == "hello there")
    assert hello.start == pytest.approx(1.5)  # 0.5 s into a region that starts at 1 s


def test_speech_regions_are_packed_into_whisper_windows() -> None:
    from buckclips.transcribe.vad import SpeechSpan, speech_regions

    spans = [SpeechSpan(10, 12), SpeechSpan(25, 27), SpeechSpan(100, 104), SpeechSpan(200, 201)]
    regions = speech_regions(spans, total_s=600)
    # 10-12 and 25-27 are 13 s apart (not merged as speech) but fit one 30 s window.
    assert [(r.start, r.end) for r in regions] == [(9, 28), (99, 105), (199, 202)]
    assert speech_regions([SpeechSpan(5, 6)], total_s=600) == []  # 1 s: skipped


@pytest.mark.parametrize(("device", "retries", "expected"), [
    ("cpu", "auto", [0.0]),  # 3 minutes of game audio: 311 s with retries, 118 s without
    ("cuda", "auto", list(backends_mod.TEMPERATURES)),
    ("cpu", True, list(backends_mod.TEMPERATURES)),
    ("cuda", False, [0.0]),
])  # fmt: skip
def test_faster_whisper_skips_retries_on_a_cpu_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, device: str, retries: object,
    expected: list[float],
) -> None:  # fmt: skip
    import importlib.machinery
    import types

    made: dict[str, object] = {}

    class FakeModel:
        def __init__(self, model: str, *, device: str, compute_type: str) -> None:
            made.update(device=device, compute_type=compute_type)

    fake = types.ModuleType("faster_whisper")
    fake.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    fake.WhisperModel = FakeModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setattr(backends_mod, "faster_whisper_device", lambda setting: device)
    s = load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)
    s.transcribe.retries = retries  # type: ignore[assignment]
    backend = backends_mod.FasterWhisperBackend(s.transcribe)
    assert backend.temperature == expected
    # "auto" lets CTranslate2 pick int8 on a CPU: 1280 s in float32, 311 s in int8.
    assert made == {"device": device, "compute_type": "auto"}
