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
from buckclips.layout import LAYOUT, parse_facecam_arg, set_facecam_override
from buckclips.layout.facecam import Face, UInt8Array, detect_facecam
from buckclips.media import find_tools, probe_media
from buckclips.models import (
    AudioPlan,
    Box,
    ClipFormat,
    CropKey,
    EditPlan,
    FacecamInfo,
    Layout,
    PlanIndex,
    RenderedClips,
    TimeRange,
    Transcript,
)
from buckclips.models.candidates import Candidate, ClipKind, Selection, WhyRecord
from buckclips.pipeline import read_model, run_pipeline, write_model
from buckclips.project import open_project
from buckclips.render import PLAN, RENDER
from buckclips.render.graph import OutputSpec, SourceFacts, composition, segment_video
from buckclips.render.plan import avoid_box, cam_crop
from buckclips.testing.synth import SynthSpec, make_stream

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


# --- geometry ----------------------------------------------------------------------------


def test_box_pixels_round_trip_and_bounds() -> None:
    b = Box.from_pixels(1440, 0, 480, 270, 1920, 1080)
    assert (b.x, b.y, b.w, b.h) == (0.75, 0.0, 0.25, 0.25)
    assert b.to_pixels(1920, 1080) == (1440, 0, 480, 270)
    with pytest.raises(ValidationError):
        Box(x=0.9, y=0, w=0.2, h=0.2)


def test_parse_facecam_arg() -> None:
    assert parse_facecam_arg("none") == {"disabled": True}
    assert parse_facecam_arg("0.75,0,0.25,0.25")["box"] == {"x": 0.75, "y": 0.0, "w": 0.25,
                                                           "h": 0.25}  # fmt: skip
    box = parse_facecam_arg("1440,0,480,270", 1920, 1080)["box"]
    assert isinstance(box, dict) and box["x"] == 0.75
    with pytest.raises(ValueError):
        parse_facecam_arg("1440,0,480,270")  # pixels without a source size
    with pytest.raises(ValueError):
        parse_facecam_arg("1,2,3")


def test_cam_crop_frames_the_face_inside_the_box() -> None:
    box = Box(x=0.75, y=0.0, w=0.25, h=0.4)
    face = Box(x=0.85, y=0.1, w=0.04, h=0.07)
    crop = cam_crop(box, face, aspect=1.6, src_w=1920, src_h=1080)
    cw, ch = crop.w * 1920, crop.h * 1080
    assert cw / ch == pytest.approx(1.6, rel=0.02)
    assert crop.x >= box.x - 1e-4 and crop.x + crop.w <= box.x + box.w + 1e-4
    assert crop.y >= box.y - 1e-4 and crop.y + crop.h <= box.y + box.h + 1e-4
    assert crop.x <= face.x and face.x + face.w <= crop.x + crop.w  # face fully in


def test_gameplay_crop_stays_off_the_overlay() -> None:
    track = [CropKey(t=0, x=0.5), CropKey(t=5, x=0.95)]
    moved = avoid_box(track, Box(x=0.8, y=0, w=0.2, h=0.25), half_width=0.25)
    assert moved[0].x == 0.5 and moved[1].x == pytest.approx(0.55)


def test_stacked_and_inset_graphs() -> None:
    out = OutputSpec(width=1080, height=1920, fps=30)
    src = SourceFacts(path=Path("x"), offset=0, width=1920, height=1080, fps=60,
                      video_index=0, audio_index=1)  # fmt: skip
    cam = Box(x=0.75, y=0, w=0.25, h=0.25)
    stacked = Layout(kind="stacked", crop_track=[CropKey(t=0, x=0.4)], facecam=cam)
    comp = composition(stacked, out)
    assert comp.cam == (0, 0, 1080, 672) and comp.game_h == 1920 - 672
    audio = AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11)
    plan = EditPlan.new(id="a", format=ClipFormat.SHORT_9X16,
                        segments=[TimeRange(start=1, end=5)], layout=stacked,
                        audio=audio)  # fmt: skip
    g = segment_video(plan, 0, src, out, None, 100.0)
    # The cam box (480x270) is cut to the band's shape (1080x672) instead of stretched.
    assert "split=2[g0][c0]" in g and "crop=434:270:1463:0" in g and "vstack=inputs=2" in g
    assert "scale=1080:1248" in g  # gameplay fills the rest
    inset = plan.model_copy(update={"layout": stacked.model_copy(update={"kind": "inset"})})
    assert "overlay=x=" in segment_video(inset, 0, src, out, None, 100.0)
    with pytest.raises(ValidationError):
        Layout(kind="stacked", crop_track=[CropKey(t=0, x=0.5)])  # no facecam box


# --- detection --------------------------------------------------------------------------


class FakeDetector:
    def __init__(self, faces: list[Face]) -> None:
        self.faces = faces

    def detect(self, frame_bgr: UInt8Array) -> list[Face]:
        return list(self.faces)


def _frames(n: int = 12, live_cam: bool = True) -> list[UInt8Array]:
    """640x360 frames: random 'gameplay' everywhere, a cam region at top right whose
    background is the same each time (plus camera noise unless ``live_cam`` is False)."""
    rng = np.random.default_rng(1)
    room = rng.integers(60, 200, (100, 160, 3), dtype=np.uint8)
    frames = []
    for _ in range(n):
        f = rng.integers(0, 255, (360, 640, 3), dtype=np.uint8)
        cam = room.astype(np.int16)
        if live_cam:
            cam = cam + rng.integers(-3, 4, cam.shape)
        f[10:110, 470:630] = np.clip(cam, 0, 255).astype(np.uint8)
        frames.append(f)
    return frames


def test_detects_a_live_facecam_region() -> None:
    face = Face(x=535, y=30, w=26, h=30, score=0.9)
    det, _ = detect_facecam(_frames(), FakeDetector([face]))
    assert det.box is not None, det.reason
    x0, y0 = det.box.x * 640, det.box.y * 360
    x1, y1 = (det.box.x + det.box.w) * 640, (det.box.y + det.box.h) * 360
    assert abs(x0 - 470) <= 12 and abs(x1 - 630) <= 16 and y0 <= 14 and abs(y1 - 110) <= 12


def test_a_still_image_face_is_not_a_facecam() -> None:
    face = Face(x=535, y=30, w=26, h=30, score=0.9)
    det, _ = detect_facecam(_frames(live_cam=False), FakeDetector([face]))
    assert det.box is None  # a logo or avatar: identical pixels in every sample


def test_full_screen_camera_is_not_an_overlay() -> None:
    det, _ = detect_facecam(_frames(), FakeDetector([Face(200, 50, 200, 220, 0.9)]))
    assert det.box is None and "full-screen" in det.reason


def test_a_full_height_camera_region_is_a_camera_shot_not_an_overlay() -> None:
    from buckclips.layout.facecam import not_an_overlay

    assert not_an_overlay(Box(x=0.75, y=0.0, w=0.25, h=0.3)) is None
    assert not_an_overlay(Box(x=0.0, y=0.6, w=0.3, h=0.4)) is None
    assert "camera shot" in (not_an_overlay(Box(x=0.33, y=0.0, w=0.31, h=1.0)) or "")
    assert "most of the frame" in (not_an_overlay(Box(x=0.0, y=0.0, w=0.8, h=0.8)) or "")


# --- end to end ----------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return load_settings(
        overrides={"paths": {"workspace_root": str(tmp_path / "p"), "cache_dir": str(tmp_path)},
                   "render": {"encoder": "libx264", "quality": "draft"}},
        user_config=tmp_path / "x", environ={}, load_dotenv_file=False,
    )  # fmt: skip


@needs_ffmpeg
def test_manual_facecam_renders_a_stacked_short(tmp_path: Path, settings: Settings) -> None:
    spec = SynthSpec(duration=30, bursts=((10.0, 13.0),), width=640, height=360)
    video = make_stream(find_tools(), tmp_path / "s.mp4", spec)
    ws = open_project(str(video), settings)
    run_pipeline(ws, settings, INGEST_STAGES)
    write_model(ws.path("transcript.json"),
                Transcript.new(backend="none", model="none", duration=30))  # fmt: skip
    why = WhyRecord(peak_time=11, fused_at_peak=1, agreeing_signals=[])
    write_model(ws.path("selection.json"), Selection.new(short=[Candidate(
        id="s01", kind=ClipKind.SHORT, start=5, end=20, peak=11, signal_score=1, score=1,
        why=why)]))  # fmt: skip
    # The synthetic stream's cam frame: a dark box at the top right (synth.make_stream).
    set_facecam_override(ws.root, "464,16,160,90")
    run_pipeline(ws, settings, [LAYOUT, PLAN, RANGES, RENDER])

    cam = read_model(ws.path("facecam.json"), FacecamInfo)
    assert cam.source == "manual" and cam.box is not None
    plan = read_model(ws.path(read_model(ws.path("plans/index.json"), PlanIndex).plans[0].path),
                      EditPlan)  # fmt: skip
    assert plan.layout.kind == "stacked" and plan.layout.facecam is not None
    clip = read_model(ws.path("clips/index.json"), RenderedClips).clips[0]
    out = ws.path(clip.path)
    info = probe_media(find_tools(), out)
    assert info.video is not None and (info.video.width, info.video.height) == (360, 640)
    raw = subprocess.run(
        [str(find_tools().ffmpeg), "-v", "error", "-ss", "2", "-i", str(out), "-frames:v", "1",
         "-vf", "format=gray", "-f", "rawvideo", "pipe:1"], capture_output=True, check=True,
    ).stdout  # fmt: skip
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(640, 360)
    cam_band = frame[: int(640 * 0.35) - 4]
    # The cam band shows the dark cam fill; the gameplay below is the bright test card.
    assert np.median(cam_band) < 60 < np.median(frame[int(640 * 0.4) :])

    set_facecam_override(ws.root, "none")
    run_pipeline(ws, settings, [LAYOUT, PLAN])
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.layout.kind == "crop"


# --- more layouts: cam at the bottom, corners, circle, blurred fill -------------------


def test_cam_positions_shapes_and_blur_graphs() -> None:
    out = OutputSpec(width=1080, height=1920, fps=30)
    src = SourceFacts(path=Path("x"), offset=0, width=1920, height=1080, fps=60,
                      video_index=0, audio_index=1)  # fmt: skip
    cam = Box(x=0.75, y=0, w=0.25, h=0.25)
    track = [CropKey(t=0, x=0.4)]
    audio = AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11)

    def graph(layout: Layout) -> str:
        plan = EditPlan.new(id="a", format=ClipFormat.SHORT_9X16,
                            segments=[TimeRange(start=1, end=5)], layout=layout,
                            audio=audio)  # fmt: skip
        return segment_video(plan, 0, src, out, None, 100.0)

    bottom = Layout(kind="stacked", crop_track=track, facecam=cam, cam_position="bottom")
    comp = composition(bottom, out)
    assert comp.cam == (0, 1920 - 672, 1080, 672) and comp.game_y == 0
    assert "[gs0][cs0]vstack" in graph(bottom)  # gameplay first, cam below

    left = Layout(kind="inset", crop_track=track, facecam=cam, cam_position="top_left")
    right = left.model_copy(update={"cam_position": "top_right"})
    lx, _, lw, _ = composition(left, out).cam or (0, 0, 0, 0)
    rx, _, rw, _ = composition(right, out).cam or (0, 0, 0, 0)
    _, _, top_w, _ = composition(left.model_copy(update={"cam_position": "top"}), out).cam or (
        0, 0, 0, 0
    )  # fmt: skip
    assert lx == 44 and rx + rw == 1080 - 44 and lw < top_w  # corners are smaller

    circle = left.model_copy(update={"cam_shape": "circle"})
    _, _, cw, ch = composition(circle, out).cam or (0, 0, 0, 0)
    assert cw == ch
    g = graph(circle)
    assert "geq=" in g and "yuva420p" in g
    # The cam box (480x270 px) is cut to a square before scaling, never stretched.
    assert "crop=270:270:" in g

    blur = graph(Layout(kind="blur"))
    assert "boxblur" in blur and "force_original_aspect_ratio=decrease" in blur
    assert "crop@" not in blur  # nothing is cut off

    with pytest.raises(ValidationError):
        Layout(kind="stacked", crop_track=track, facecam=cam, cam_position="top_left")
    with pytest.raises(ValidationError):
        Layout(kind="inset", crop_track=track, facecam=cam, cam_position="bottom")
    with pytest.raises(ValidationError):
        Layout(kind="stacked", crop_track=track, facecam=cam, cam_shape="circle")


def test_cam_options_fall_back_to_what_a_layout_can_draw() -> None:
    from buckclips.render.plan import cam_options

    assert cam_options("stacked", "top_right", "circle") == {"cam_position": "top",
                                                              "cam_shape": "rect"}  # fmt: skip
    assert cam_options("stacked", "bottom", "rect")["cam_position"] == "bottom"
    assert cam_options("inset", "bottom", "circle") == {"cam_position": "top",
                                                         "cam_shape": "circle"}  # fmt: skip
    assert cam_options("inset", "top_right", "rect")["cam_position"] == "top_right"


@needs_ffmpeg
@pytest.mark.parametrize(
    ("render", "check"),
    [
        ({"short_layout": "stacked", "cam_position": "bottom"}, "bottom_band_is_cam"),
        ({"short_layout": "inset", "cam_position": "top_right", "cam_shape": "circle"},
         "round_cam_top_right"),
        ({"short_layout": "blur"}, "no_black_bars"),
    ],
)  # fmt: skip
def test_new_layouts_render(
    tmp_path: Path, settings: Settings, render: dict[str, str], check: str
) -> None:
    settings = settings.model_copy(
        update={"render": settings.render.model_copy(update=render)}, deep=True
    )
    spec = SynthSpec(duration=30, bursts=((10.0, 13.0),), width=640, height=360)
    video = make_stream(find_tools(), tmp_path / "s.mp4", spec)
    ws = open_project(str(video), settings)
    run_pipeline(ws, settings, INGEST_STAGES)
    write_model(ws.path("transcript.json"),
                Transcript.new(backend="none", model="none", duration=30))  # fmt: skip
    why = WhyRecord(peak_time=11, fused_at_peak=1, agreeing_signals=[])
    write_model(ws.path("selection.json"), Selection.new(short=[Candidate(
        id="s01", kind=ClipKind.SHORT, start=5, end=20, peak=11, signal_score=1, score=1,
        why=why)]))  # fmt: skip
    set_facecam_override(ws.root, "464,16,160,90")  # the synthetic cam: dark, top right
    run_pipeline(ws, settings, [LAYOUT, PLAN, RANGES, RENDER])

    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    clip = read_model(ws.path("clips/index.json"), RenderedClips).clips[0]
    raw = subprocess.run(
        [str(find_tools().ffmpeg), "-v", "error", "-ss", "2", "-i", str(ws.path(clip.path)),
         "-frames:v", "1", "-vf", "format=gray", "-f", "rawvideo", "pipe:1"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    frame = np.frombuffer(raw, dtype=np.uint8).reshape(640, 360)
    if check == "bottom_band_is_cam":
        assert plan.layout.kind == "stacked" and plan.layout.cam_position == "bottom"
        assert np.median(frame[int(640 * 0.65) + 4 :]) < 60 < np.median(frame[: int(640 * 0.6)])
    elif check == "round_cam_top_right":
        assert plan.layout.cam_shape == "circle" and plan.layout.cam_position == "top_right"
        assert plan.layout.facecam is not None
        x, y, w, h = composition(plan.layout, OutputSpec(360, 640, 30)).cam or (0, 0, 0, 0)
        rgb = subprocess.run(
            [str(find_tools().ffmpeg), "-v", "error", "-ss", "2", "-i", str(ws.path(clip.path)),
             "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            capture_output=True, check=True,
        ).stdout  # fmt: skip
        px = np.frombuffer(rgb, dtype=np.uint8).reshape(640, 360, 3).astype(int)
        mid, corner = px[y + h // 2, x + w // 2], px[y + 3, x + 3]
        assert mid.max() < 60 and mid.max() - mid.min() < 20  # the cam: dark grey
        assert corner.max() - corner.min() > 60  # outside the circle: the coloured game
    else:
        assert plan.layout.kind == "blur"
        # The game sits in the middle; above and below it is its blurred copy, not black.
        assert np.median(frame[:40]) > 20 and np.median(frame[-40:]) > 20


def test_captions_sit_on_the_seam_wherever_the_cam_is() -> None:
    from buckclips.render.stage import seam

    cam = Box(x=0.75, y=0, w=0.25, h=0.25)
    track = [CropKey(t=0, x=0.4)]
    top = Layout(kind="stacked", crop_track=track, facecam=cam, cam_share=0.35)
    assert seam(top) == 0.35
    assert seam(top.model_copy(update={"cam_position": "bottom"})) == pytest.approx(0.65)
    assert seam(Layout(kind="blur")) is None
