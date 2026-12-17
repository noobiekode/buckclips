"""The two-speaker split layout (two people in two stacked bands)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from buckclips.config import Settings, load_settings
from buckclips.ingest import INGEST_STAGES
from buckclips.ingest.ranges import RANGES
from buckclips.layout.facecam import Face
from buckclips.media import find_tools
from buckclips.models import (
    Box,
    ClipFormat,
    CropKey,
    EditPlan,
    Layout,
    RenderedClips,
    TimeRange,
    Transcript,
)
from buckclips.models.candidates import Candidate, ClipKind, Selection, WhyRecord
from buckclips.pipeline import read_model, run_pipeline, write_model
from buckclips.project import open_project
from buckclips.render import PLAN, RENDER
from buckclips.render import plan as plan_mod
from buckclips.render import speakers as sp
from buckclips.render.graph import split_aspect
from buckclips.render.stage import seam

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

W, H = 480, 270
ASPECT = split_aspect(ClipFormat.SHORT_9X16)  # 9:8, half of a 9:16 frame


def face_at(cx: float, size: float = 0.25) -> Face:
    h = size * H
    return Face(x=cx * W - h / 2, y=0.3 * H, w=h, h=h, score=0.9)


def frames(n: int, *where: float) -> list[list[tuple[Face, float]]]:
    return [[(face_at(cx), 0.5) for cx in where] for _ in range(n)]


def test_band_shape_is_half_a_short() -> None:
    assert split_aspect(ClipFormat.SHORT_9X16) == pytest.approx(9 / 8)


def test_two_people_side_by_side_get_a_band_each_left_first() -> None:
    boxes = sp.two_people(frames(30, 0.72, 0.28), W, H, ASPECT)
    assert boxes is not None and len(boxes) == 2
    left, right = boxes
    assert left.x + left.w / 2 == pytest.approx(0.28, abs=0.02)
    assert right.x + right.w / 2 == pytest.approx(0.72, abs=0.02)
    for b in boxes:
        assert b.x >= 0 and b.y >= 0 and b.x + b.w <= 1 and b.y + b.h <= 1
        # The band's shape in source pixels, so nothing is stretched.
        assert (b.w * W) / (b.h * H) == pytest.approx(ASPECT, rel=0.02)
        # Face and shoulders: about three face heights tall.
        assert b.h == pytest.approx(3 * 0.25, abs=0.02)


def test_no_split_without_two_people_together() -> None:
    assert sp.two_people(frames(30, 0.5), W, H, ASPECT) is None  # one person
    assert sp.two_people(frames(30, 0.45, 0.55), W, H, ASPECT) is None  # too close
    # An edited podcast: close-ups of one, then of the other, never together.
    cuts = frames(15, 0.3) + frames(15, 0.7)
    assert sp.two_people(cuts, W, H, ASPECT) is None
    # Together only a third of the time.
    mostly_one = frames(20, 0.3) + frames(10, 0.3, 0.7)
    assert sp.two_people(mostly_one, W, H, ASPECT) is None


def test_a_face_near_the_edge_keeps_its_box_inside_the_frame() -> None:
    boxes = sp.two_people(frames(30, 0.04, 0.96), W, H, ASPECT)
    assert boxes is not None
    assert boxes[0].x == 0 and boxes[1].x + boxes[1].w == pytest.approx(1, abs=0.001)


def test_split_layout_needs_two_people() -> None:
    box = Box(x=0, y=0, w=0.4, h=0.8)
    Layout(kind="split", people=[box, box])
    with pytest.raises(ValidationError, match="two people"):
        Layout(kind="split", people=[box])
    assert seam(Layout(kind="split", people=[box, box])) == 0.5


def test_split_falls_back_to_the_speaker_when_two_aren_t_on_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from buckclips.models import MediaFiles, VideoStream

    warnings: list[str] = []
    monkeypatch.setattr(plan_mod, "split_people", lambda *a, **k: None)
    monkeypatch.setattr(plan_mod, "speaker_track", lambda *a, **k: None)
    monkeypatch.setattr(plan_mod, "motion_track", lambda *a, **k: [CropKey(t=0, x=0.4)])
    monkeypatch.setattr(plan_mod, "find_tools", lambda *a: None)
    monkeypatch.setattr(plan_mod, "YuNetDetector", lambda: None)
    s = load_settings(overrides={"render": {"short_layout": "split"}}, user_config=tmp_path / "x",
                      environ={}, load_dotenv_file=False)  # fmt: skip
    ctx = SimpleNamespace(settings=s, workspace=SimpleNamespace(path=Path), warn=warnings.append)
    media = MediaFiles.new(audio="a.wav", proxy="proxy.mp4")
    video = VideoStream(index=0, codec="h264", width=1920, height=1080, fps=30)
    layout = plan_mod.build_layout(ctx, media, video, ClipFormat.SHORT_9X16,  # type: ignore[arg-type]
                                   TimeRange(start=0, end=30))  # fmt: skip
    assert layout.kind == "crop" and "two people" in warnings[0]


# --- a real render -------------------------------------------------------------------


def _two_halves(path: Path) -> Path:
    """30 s of a frame whose left half is red and right half blue, with a tone."""
    subprocess.run(
        [str(find_tools().ffmpeg), "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=c=0xd02020:s=320x360:r=25:d=30",
         "-f", "lavfi", "-i", "color=c=0x2040e0:s=320x360:r=25:d=30",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=30",
         "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]", "-map", "[v]", "-map", "2:a",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )  # fmt: skip
    return path


@needs_ffmpeg
def test_a_split_renders_each_person_in_their_own_band(tmp_path: Path) -> None:
    settings: Settings = load_settings(
        overrides={"paths": {"workspace_root": str(tmp_path / "p"), "cache_dir": str(tmp_path)},
                   "render": {"encoder": "libx264", "quality": "draft"}},
        user_config=tmp_path / "x", environ={}, load_dotenv_file=False,
    )  # fmt: skip
    video = _two_halves(tmp_path / "two.mp4")
    ws = open_project(str(video), settings)
    run_pipeline(ws, settings, INGEST_STAGES)
    write_model(ws.path("transcript.json"),
                Transcript.new(backend="none", model="none", duration=30))  # fmt: skip
    why = WhyRecord(peak_time=11, fused_at_peak=1, agreeing_signals=[])
    write_model(ws.path("selection.json"), Selection.new(short=[Candidate(
        id="s01", kind=ClipKind.SHORT, start=5, end=20, peak=11, signal_score=1, score=1,
        why=why)]))  # fmt: skip
    run_pipeline(ws, settings, [PLAN])
    # Two "people": the red left half and the blue right half.
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    people = [Box(x=0.05, y=0.1, w=0.4, h=0.8), Box(x=0.55, y=0.1, w=0.4, h=0.8)]
    write_model(ws.path("plans/s01.json"), plan.model_copy(
        update={"layout": Layout(kind="split", people=people)}))  # fmt: skip
    run_pipeline(ws, settings, [RANGES, RENDER])

    clip = read_model(ws.path("clips/index.json"), RenderedClips).clips[0]
    raw = subprocess.run(
        [str(find_tools().ffmpeg), "-v", "error", "-ss", "2", "-i", str(ws.path(clip.path)),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(640, 360, 3).astype(int)
    top = np.median(frame[20:280].reshape(-1, 3), axis=0)
    bottom = np.median(frame[360:620].reshape(-1, 3), axis=0)
    assert top[0] > 150 and top[2] < 90, top  # red: the left person on top
    assert bottom[2] > 150 and bottom[0] < 90, bottom  # blue: the right person below
