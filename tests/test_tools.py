"""Free tools: subtitles and the whole-video selection (buckclips.tools)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_server import _project

from buckclips.models import Transcript, Word
from buckclips.models.candidates import ClipKind
from buckclips.models.source import SourceInfo, SourceKind
from buckclips.models.transcript import Segment
from buckclips.pipeline import Workspace, write_model
from buckclips.render.captions import TimedWord
from buckclips.tools import format_cues, subtitles, whole_video_selection


def test_srt_and_vtt_cues() -> None:
    words = [TimedWord(0.0, 0.4, "No"), TimedWord(0.4, 0.8, "way."),
             TimedWord(2.0, 2.5, "Clip"), TimedWord(2.5, 3.0, "it")]  # fmt: skip
    srt = format_cues(words, "srt")
    assert srt.splitlines()[:4] == ["1", "00:00:00,000 --> 00:00:00,800", "No way.", ""]
    assert "2\n00:00:02,000 --> 00:00:03,000\nClip it" in srt  # a pause starts a new cue
    vtt = format_cues(words, "vtt")
    assert vtt.startswith("WEBVTT\n\n00:00:00.000 --> 00:00:00.800\nNo way.")


def test_long_videos_get_hours_in_timestamps() -> None:
    srt = format_cues([TimedWord(3725.5, 3726.25, "gg")], "srt")
    assert "01:02:05,500 --> 01:02:06,250" in srt


def test_project_subtitles_from_the_transcript(tmp_path: Path) -> None:
    ws = Workspace.open_or_create(tmp_path / "p", source="x.mp4")
    words = [Word(start=1, end=1.4, text=" hi"), Word(start=1.5, end=2, text=" there")]
    seg = Segment(start=1, end=2, text=" hi there", words=words)
    transcript = Transcript.new(language="en", backend="t", model="t", duration=3, segments=[seg])
    write_model(ws.path("transcript.json"), transcript)
    out = subtitles(ws, "srt")
    assert out == ws.path("subtitles.srt")
    assert "00:00:01,000 --> 00:00:02,000\nhi there" in out.read_text()


def test_clip_subtitles_are_in_the_clips_time(tmp_path: Path) -> None:
    root = tmp_path / "projects"
    _project(root)  # clip s01 covers source 10-20 s, words at 10, 11, …
    ws = Workspace(root / "demo-1234")
    out = subtitles(ws, "vtt", clip="s01")
    assert out == ws.path("clips/s01/captions.vtt")
    text = out.read_text()
    assert text.startswith("WEBVTT") and "00:00:00.000 --> " in text and "w0" in text
    with pytest.raises(FileNotFoundError):
        subtitles(ws, "srt", clip="nope")


def test_whole_video_selection(tmp_path: Path) -> None:
    ws = Workspace.open_or_create(tmp_path / "p", source="x.mp4")
    info = SourceInfo.new(kind=SourceKind.LOCAL, input="x.mp4", platform="local", title="x",
                          duration=42.5, download_mode="local")  # fmt: skip
    write_model(ws.path("source.json"), info)
    short = whole_video_selection(ws, "short")
    assert len(short.short) == 1 and not short.long
    c = short.short[0]
    assert (c.start, c.end, c.kind) == (0.0, 42.5, ClipKind.SHORT)
    long = whole_video_selection(ws, "long")
    assert long.long[0].kind is ClipKind.LONG and not long.short
