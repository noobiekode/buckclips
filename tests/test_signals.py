"""Signals on synthetic data with known highlight times."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from buckclips.config import Settings, load_settings
from buckclips.ingest import INGEST_STAGES
from buckclips.media import find_tools
from buckclips.models import (
    ChatLog,
    ChatMessage,
    HeatmapPoint,
    Segment,
    SourceInfo,
    SourceKind,
    Transcript,
    Word,
)
from buckclips.models.signals import SignalIndex, SignalSeries
from buckclips.pipeline import Workspace, read_model, run_pipeline, write_model
from buckclips.project import open_project
from buckclips.signals import SIGNALS, SignalInputs
from buckclips.signals.text import ChatSignals, HeatmapSignal, TranscriptCues
from buckclips.signals.video import detect_cuts
from buckclips.testing.synth import SynthSpec, make_chat, make_stream

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

SPEC = SynthSpec(duration=40, bursts=((15.0, 18.0),), width=640, height=360)


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(
        overrides={"paths": {"workspace_root": str(tmp_path / "projects")}},
        user_config=tmp_path / "x",
        environ={},
        load_dotenv_file=False,
    )


def _peak_time(s: SignalSeries) -> float:
    return float(np.argmax(s.values)) * s.hop_s


@needs_ffmpeg
def test_signals_find_the_synthetic_burst(tmp_path: Path, settings: Settings) -> None:
    video = make_stream(find_tools(), tmp_path / "s.mp4", SPEC)
    chat = make_chat(tmp_path / "chat.jsonl", SPEC)
    ws = open_project(str(video), settings, chat_file=chat)
    run_pipeline(ws, settings, INGEST_STAGES)
    write_model(ws.path("transcript.json"),
                Transcript.new(backend="none", model="none", duration=40))  # fmt: skip
    run_pipeline(ws, settings, [SIGNALS])

    index = read_model(ws.path("signals/index.json"), SignalIndex)
    assert index.signals["audio.loudness"] and index.signals["video.motion"]
    assert index.signals["chat.velocity"]
    assert not index.signals["transcript.cues"]  # empty transcript: unavailable, not error

    def load(name: str) -> SignalSeries:
        return read_model(ws.path(f"signals/{name}.json"), SignalSeries)

    burst_start, burst_end = SPEC.bursts[0]
    for name in ("audio.loudness", "audio.onset", "video.motion"):
        t = _peak_time(load(name))
        assert burst_start - 1 <= t <= burst_end + 1, (name, t)

    loud = np.array(load("audio.loudness").values)
    assert loud[int(16 / 0.5)] - np.median(loud) > 20  # the burst is >20 dB above the floor

    hype_peak = _peak_time(load("chat.hype"))
    assert burst_start + SPEC.chat_lag_s - 2 <= hype_peak <= burst_end + SPEC.chat_lag_s + 3

    static = np.array(load("video.static").values)
    assert static.mean() < 0.2  # the moving test pattern is not a "static screen"


@needs_ffmpeg
def test_still_screen_is_flagged_static(tmp_path: Path, settings: Settings) -> None:
    from buckclips.media import run_ffmpeg

    out = tmp_path / "brb.mp4"
    run_ffmpeg(
        find_tools(),
        ["-f", "lavfi", "-i", "color=c=0x334455:s=320x180:r=30:d=25",
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "25",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)],
    )  # fmt: skip
    ws = open_project(str(out), settings)
    run_pipeline(ws, settings, INGEST_STAGES)
    write_model(ws.path("transcript.json"),
                Transcript.new(backend="none", model="none", duration=25))  # fmt: skip
    run_pipeline(ws, settings, [SIGNALS])
    static = read_model(ws.path("signals/video.static.json"), SignalSeries)
    assert np.mean(static.values) > 0.9


def test_detect_cuts_ignores_motion_without_picture_change() -> None:
    hist = np.full(100, 0.05)
    motion = np.full(100, 3.0)
    motion[30] = 40.0  # big motion, same histogram: fast camera pan, not a cut
    hist[60], motion[60] = 1.4, 45.0  # whole picture changes: a cut
    cuts = detect_cuts(hist, motion)
    assert list(np.nonzero(cuts)[0]) == [60]


def _inputs(tmp_path: Path, settings: Settings, duration: float = 60) -> SignalInputs:
    ws = Workspace.open_or_create(tmp_path / "p")
    write_model(
        ws.path("source.json"),
        SourceInfo.new(kind=SourceKind.LOCAL, input="x", platform="local", title="t",
                       duration=duration, download_mode="local",
                       heatmap=[HeatmapPoint(start=0, end=30, value=0.2),
                                HeatmapPoint(start=30, end=60, value=1.0)]),
    )  # fmt: skip
    return SignalInputs(workspace=ws, settings=settings, hop_s=0.5)


def test_transcript_cues_hit_lexicon(tmp_path: Path, settings: Settings) -> None:
    inputs = _inputs(tmp_path, settings)
    words = [Word(start=40 + i * 0.2, end=40.2 + i * 0.2, text=" x") for i in range(5)]
    write_model(
        inputs.workspace.path("transcript.json"),
        Transcript.new(language="en", backend="t", model="t", duration=60, segments=[
            Segment(start=5, end=7, text=" okay so I'm going to the shop"),
            Segment(start=40, end=41, text=" NO WAY! Let's go!", words=words),
        ]),
    )  # fmt: skip
    cues = TranscriptCues().compute(inputs)[0]
    assert cues.available
    assert _peak_time(cues) == pytest.approx(40.5, abs=0.5)
    assert {e.label for e in cues.events} == {"hype"}


def test_chat_counts_people_not_spam(tmp_path: Path, settings: Settings) -> None:
    inputs = _inputs(tmp_path, settings)
    msgs = [ChatMessage(t=10 + i * 0.1, author="spammer", text="KEKW KEKW KEKW", emotes=["KEKW"])
            for i in range(30)]  # fmt: skip
    msgs += [ChatMessage(t=40 + i * 0.1, author=f"u{i}", text="POG", emotes=["POG"])
             for i in range(15)]  # fmt: skip
    write_model(inputs.workspace.path("chat.json"),
                ChatLog.new(available=True, source="test", messages=msgs))  # fmt: skip
    velocity, hype = ChatSignals().compute(inputs)
    v = np.array(velocity.values)
    assert v[int(41 / 0.5)] > 5 * v[int(11 / 0.5)]  # 15 people beat 1 spammer
    assert any(e.label == "hype" for e in hype.events)


def test_heatmap_resampled(tmp_path: Path, settings: Settings) -> None:
    s = HeatmapSignal().compute(_inputs(tmp_path, settings))[0]
    assert len(s.values) == 120
    assert s.values[-1] == pytest.approx(1.0)
    assert s.values[0] == pytest.approx(0.2)


def test_distinct_in_window_matches_brute_force() -> None:
    from buckclips.signals.text import _distinct_in_window

    rng = np.random.default_rng(1)
    bins = [{f"a{x}" for x in rng.integers(0, 8, rng.integers(0, 4))} for _ in range(50)]
    for window in (1, 4, 5, 10):
        got = _distinct_in_window(bins, window)
        lo, hi = window // 2, window - 1 - window // 2
        want = [len(set().union(*bins[max(0, i - lo) : i + hi + 1])) for i in range(50)]
        assert list(got) == want, window
