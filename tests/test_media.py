import shutil
import subprocess
from pathlib import Path

import pytest

from buckclips.media import (
    MediaToolError,
    escape_filter_value,
    find_tools,
    probe_media,
    run_ffmpeg,
    select_encoder,
)

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture(scope="module")
def sample(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("media") / "sample.mp4"
    tools = find_tools()
    run_ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
            "-f", "lavfi", "-i", "sine=f=440:d=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out),
        ],
    )  # fmt: skip
    return out


def test_find_tools_reports_capabilities() -> None:
    tools = find_tools()
    assert tools.ffprobe.is_file()
    assert "ebur128" in tools.filters
    assert "libx264" in tools.encoders or tools.encoders


def test_probe_media(sample: Path) -> None:
    info = probe_media(find_tools(), sample)
    assert 1.9 < info.duration < 2.2
    assert info.video is not None
    assert (info.video.width, info.video.height) == (320, 180)
    assert info.video.fps == pytest.approx(30, abs=0.01)
    main = info.main_audio()
    assert main is not None and main.codec == "aac"


def test_probe_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(MediaToolError):
        probe_media(find_tools(), tmp_path / "nope.mp4")


def test_escape_survives_hostile_filename(tmp_path: Path, sample: Path) -> None:
    # Characters special at both filtergraph parsing levels.
    hostile = tmp_path / "it's [a]: clip, v1; final.mp4"
    shutil.copy(sample, hostile)
    tools = find_tools()
    graph = f"movie=filename={escape_filter_value(str(hostile))}"
    proc = subprocess.run(
        [str(tools.ffmpeg), "-hide_banner", "-v", "error", "-f", "lavfi", "-i", graph,
         "-frames:v", "1", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stderr


def test_select_encoder_auto_and_forced(tmp_path: Path) -> None:
    tools = find_tools()
    auto = select_encoder(tools, tmp_path)
    assert auto.name in tools.encoders
    assert (tmp_path / "encoders.json").exists()
    # second call is served from cache
    assert select_encoder(tools, tmp_path).name == auto.name
    forced = select_encoder(tools, tmp_path, "libx264")
    assert forced.name == "libx264" and not forced.hardware
    assert "-crf" in forced.video_args()
