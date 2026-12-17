"""Encoder choice without x264: the LGPL ffmpeg the desktop app bundles (ADR 0031)."""

from __future__ import annotations

from pathlib import Path

import pytest

from buckclips.ingest.derive import proxy_video_args
from buckclips.media.encoders import EncoderChoice, select_encoder, software_fallback
from buckclips.media.tools import FFmpegTools


def _tools(*encoders: str) -> FFmpegTools:
    return FFmpegTools(
        ffmpeg=Path("/x/ffmpeg"),
        ffprobe=Path("/x/ffprobe"),
        version="8.1",
        major_version=8,
        encoders=frozenset(encoders),
    )


def test_software_fallback_is_one_this_ffmpeg_has() -> None:
    assert software_fallback(_tools("libx264", "libopenh264")) == "libx264"
    assert software_fallback(_tools("libopenh264", "mpeg4")) == "libopenh264"
    assert software_fallback(_tools("mpeg4")) == "mpeg4"


def test_auto_without_x264_never_picks_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import buckclips.media.encoders as enc

    # No hardware encoder works on this "machine".
    monkeypatch.setattr(enc, "probe_encoder", lambda tools, name: (name == "libopenh264", False))
    choice = select_encoder(_tools("h264_videotoolbox", "h264_mf", "libopenh264"), tmp_path)
    assert choice.name == "libopenh264" and not choice.hardware
    assert "-preset" not in choice.video_args()


@pytest.mark.parametrize("name", ["h264_amf", "h264_mf", "libopenh264", "mpeg4"])
def test_every_encoder_gets_its_own_options(name: str) -> None:
    for quality in ("high", "draft"):
        args = EncoderChoice(name=name, hardware=False).video_args(quality=quality)
        assert args[:2] == ["-c:v", name]
        assert "-crf" not in args  # x264-only options would make ffmpeg fail
        assert "-pix_fmt" in args


def test_proxy_uses_what_the_build_has(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    assert proxy_video_args(_tools("libx264"))[:2] == ["-c:v", "libx264"]
    monkeypatch.setattr(sys, "platform", "darwin")
    assert proxy_video_args(_tools("h264_videotoolbox", "libopenh264"))[1] == "h264_videotoolbox"
    monkeypatch.setattr(sys, "platform", "win32")
    assert proxy_video_args(_tools("h264_videotoolbox", "libopenh264"))[1] == "libopenh264"
    assert proxy_video_args(_tools())[1] == "mpeg4"
    assert all("-preset" not in proxy_video_args(_tools(e)) for e in ("libopenh264", "mpeg4"))
