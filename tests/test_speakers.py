"""Speaker tracking for podcast-style shorts (render/speakers.py, ADR 0037)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from buckclips.layout.facecam import Face, UInt8Array
from buckclips.media import find_tools
from buckclips.models import Box, CropKey, Layout, TimeRange, Word
from buckclips.render import speakers as sp
from buckclips.render.graph import sendcmd_script, x_at

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

W, H = 480, 270
FPS = sp.SPEAKER_FPS


def face_at(cx: float, size: float = 0.3) -> Face:
    """A face centred at ``cx`` (fraction of width), ``size`` of the frame height."""
    h = size * H
    return Face(x=cx * W - h / 2, y=0.2 * H, w=h, h=h, score=0.9)


def frames(
    n: int, people: dict[float, list[float]], size: float = 0.3
) -> list[list[tuple[Face, float]]]:
    """``n`` frames; ``people`` maps a face position to its mouth activity per frame."""
    return [[(face_at(cx, size), acts[i]) for cx, acts in people.items()] for i in range(n)]


def talk(n: int, ranges: list[tuple[int, int]], loud: float = 0.9) -> list[float]:
    """Mouth activity that is ``loud`` inside ``ranges`` of frames and quiet elsewhere."""
    acts = [0.35] * n
    for a, b in ranges:
        for i in range(a, b):
            acts[i] = loud
    return acts


def times(n: int, start: float = 0.0) -> np.ndarray:
    return start + np.arange(n) / FPS


# --- faces and tracks ---------------------------------------------------------------


def test_faces_link_into_one_track_per_person() -> None:
    det = frames(20, {0.25: [1.0] * 20, 0.75: [1.0] * 20})
    det[5].append((face_at(0.5, size=0.04), 9.0))  # a tiny face in the background
    tracks = sp.link_faces(det, W, H)
    assert [round(t.centre(), 2) for t in sorted(tracks, key=lambda t: t.centre())] == [0.25, 0.75]


def test_faces_in_the_facecam_overlay_are_not_people_on_set() -> None:
    det = frames(10, {0.85: [1.0] * 10})
    overlay = Box(x=0.7, y=0.0, w=0.3, h=0.6)
    assert sp.link_faces(det, W, H, exclude=overlay) == []
    assert sp.people_share(det, W, H, exclude=overlay) == 0.0
    assert sp.people_share(det, W, H) == 1.0


def test_a_face_seen_in_a_few_frames_is_not_a_person() -> None:
    det: list[list[tuple[Face, float]]] = [[] for _ in range(20)]
    det[3] = [(face_at(0.5), 1.0)]
    assert sp.link_faces(det, W, H) == []


def test_mouth_activity_ignores_a_head_moving_as_a_whole() -> None:
    rng = np.random.default_rng(1)
    still: UInt8Array = rng.integers(0, 255, (H, W), dtype=np.uint8)
    face = face_at(0.5)
    # Talking: the lower part of the face changes, the rest doesn't.
    talking = still.copy()
    y0, y1 = int(face.y + 0.68 * face.h), int(face.y + 0.95 * face.h)
    x0, x1 = int(face.x + 0.3 * face.w), int(face.x + 0.7 * face.w)
    talking[y0:y1, x0:x1] = 255 - talking[y0:y1, x0:x1]
    # Moving: the whole head shifts, and the detector's box moves with it.
    moved: UInt8Array = np.roll(still, 6, axis=1)
    moved_face = Face(x=face.x + 6, y=face.y, w=face.w, h=face.h, score=0.9)
    talk_score = sp.mouth_activity(still, face, talking, face)
    move_score = sp.mouth_activity(still, face, moved, moved_face)
    assert talk_score > 1.0
    assert move_score < 0.1


# --- who gets the shot --------------------------------------------------------------


def test_the_shot_follows_whoever_talks() -> None:
    n = 60  # 12 s: A talks for 6 s, then B
    det = frames(n, {0.25: talk(n, [(0, 30)]), 0.75: talk(n, [(30, 60)])})
    tracks = sp.link_faces(det, W, H)
    who = sp.choose_speakers(tracks, np.ones(n, dtype=bool))
    a = next(i for i, t in enumerate(tracks) if t.centre() < 0.5)
    assert who[:30] == [a] * 30
    switch = who.index(1 - a)
    assert 30 <= switch <= 30 + round(1.2 * FPS)  # after a short lead, not instantly
    assert who[switch:] == [1 - a] * (n - switch)


def test_a_short_interjection_does_not_cut() -> None:
    n = 50
    # B says "yeah" (half a second) while A talks.
    det = frames(n, {0.25: talk(n, [(0, 50)], loud=0.8), 0.75: talk(n, [(20, 23)], loud=2.0)})
    tracks = sp.link_faces(det, W, H)
    who = sp.choose_speakers(tracks, np.ones(n, dtype=bool))
    assert len(set(who)) == 1


def test_mouth_movement_outside_speech_does_not_count() -> None:
    n = 50
    # B laughs (mouth moving) in a pause; A is the one with words.
    det = frames(n, {0.25: talk(n, [(0, 50)], loud=0.8), 0.75: talk(n, [(25, 50)], loud=2.0)})
    words = [Word(start=0.0, end=4.9, text=" talk")]  # speech ends at 5 s (frame 25)
    tracks = sp.link_faces(det, W, H)
    who = sp.choose_speakers(tracks, sp.speech_mask(times(n), words))
    assert len(set(who)) == 1


def test_people_who_fit_in_the_window_are_framed_together() -> None:
    n = 40
    # Two smaller faces side by side span about a quarter of the frame.
    det = frames(n, {0.42: talk(n, [(0, 20)]), 0.58: talk(n, [(20, 40)])}, size=0.15)
    tracks = sp.link_faces(det, W, H)
    shots = sp.shots_in_scene(times(n), tracks, sp.choose_speakers(tracks, np.ones(n, bool)),
                              half_width=0.16)  # fmt: skip
    assert len(shots) == 1 and shots[0][1] == pytest.approx(0.5, abs=0.02)


# --- cuts ---------------------------------------------------------------------------


def test_shots_become_hard_cuts() -> None:
    keys = sp.keys_from_shots([(0.0, 0.3), (4.0, 0.7), (4.0, 0.7), (9.0, 0.3)])
    assert [(k.t, k.x) for k in keys] == [
        (0.0, 0.3), (4.0, 0.3), (4.0, 0.7), (9.0, 0.7), (9.0, 0.3),
    ]  # fmt: skip
    Layout(kind="crop", crop_track=keys)  # same-time keys are valid


def test_the_renderer_cuts_instead_of_panning() -> None:
    track = [CropKey(t=0.0, x=0.3), CropKey(t=4.0, x=0.3), CropKey(t=4.0, x=0.7)]
    assert x_at(track, 3.99) == 0.3
    assert x_at(track, 4.0) == 0.7
    assert x_at(track, 4.0, before=True) == 0.3
    left, script = sendcmd_script(track, TimeRange(start=0.0, end=8.0), "crop@c0", 1920, 608)
    assert left == pytest.approx(0.3 * 1920 - 304)
    assert script is not None
    lines = script.strip().splitlines()
    assert lines == [f"0.000 crop@c0 x {0.3 * 1920 - 304:.2f};",
                     f"4.000 crop@c0 x {0.7 * 1920 - 304:.2f};"]  # fmt: skip


def test_a_cut_at_the_start_of_a_segment_starts_on_the_new_shot() -> None:
    track = [CropKey(t=2.0, x=0.3), CropKey(t=5.0, x=0.3), CropKey(t=5.0, x=0.7)]
    left, script = sendcmd_script(track, TimeRange(start=5.0, end=9.0), "crop@c0", 1920, 608)
    assert left == pytest.approx(0.7 * 1920 - 304) and script is None


def test_camera_cuts_come_from_scene_scores() -> None:
    lines = []
    for i in range(300):
        t = i / 24
        score = 0.002 if i not in (100, 101, 200) else (0.15 if i != 101 else 0.12)
        lines += [f"[Parsed_metadata_5 @ 0x1] frame:{i} pts:{i} pts_time:{t:.4f}",
                  f"[Parsed_metadata_5 @ 0x1] lavfi.scene_score={score:.6f}"]  # fmt: skip
    cuts = sp.parse_cuts("\n".join(lines), start=10.0)
    # 100 and 101 are one cut (the stronger frame wins); dark-footage scores still count.
    assert cuts == [round(10 + 100 / 24, 3), round(10 + 200 / 24, 3)]
    assert sp.parse_cuts("no scores here", 0.0) == []


def test_frame_times_come_from_showinfo() -> None:
    log = "\n".join(f"[Parsed_showinfo_2 @ 0x1] n:{i:4d} pts:{41 + i:7d} pts_time:{8.2 + i / 5:.1f}"
                    " duration:1" for i in range(3))  # fmt: skip
    assert sp.frame_times(log, 100.0) == [108.2, 108.4, 108.6]


def test_scenes_split_frames_at_cuts() -> None:
    t = times(50)  # 0 .. 9.8 s
    assert sp.scenes(t, [4.1, 7.0]) == [(0, 21, 0.0), (21, 35, 4.1), (35, 50, 7.0)]
    assert sp.scenes(t, []) == [(0, 50, 0.0)]


def test_each_camera_shot_is_framed_on_its_own() -> None:
    n = 50
    t = times(n)
    # A close-up of one person left of centre, then a cut to a close-up of the other.
    det = [[(face_at(0.35), 1.0)] for _ in range(25)] + [[(face_at(0.62), 1.0)]
                                                        for _ in range(25)]  # fmt: skip
    keys = sp.track_speakers(t, det, [4.93], W, H, half_width=0.16)
    assert [(k.t, k.x) for k in keys] == [(0.0, 0.35), (4.93, 0.35), (4.93, 0.62)]


def test_no_one_on_camera_gives_no_track() -> None:
    assert sp.track_speakers(times(10), [[] for _ in range(10)], [], W, H, half_width=0.16) == []


# --- on real video ------------------------------------------------------------------


class NoFaces:
    def detect(self, frame_bgr: UInt8Array) -> list[Face]:
        return []


@needs_ffmpeg
def test_decoding_finds_frame_times_and_a_hard_cut(tmp_path: Path) -> None:
    video = tmp_path / "cut.mp4"
    # Dark grey for 3 s, then a hard cut to a slightly lighter frame: a cut in dim
    # footage scores far below FFmpeg's usual 0.3 but must still be found.
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=c=0x101418:s=320x180:r=24:d=3",
         "-f", "lavfi", "-i", "color=c=0x2a2f36:s=320x180:r=24:d=3",
         "-filter_complex", "[0:v][1:v]concat=n=2:v=1,noise=alls=6:allf=t[v]",
         "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
        check=True,
    )  # fmt: skip
    tools = find_tools(None, None)
    t, det, cuts, w, h = sp.decode_and_detect(tools, video, 1.0, 5.0, 320, 180, NoFaces())
    assert len(det) == len(t) == 20
    assert t[0] == pytest.approx(1.0, abs=0.01) and t[-1] == pytest.approx(4.8, abs=0.01)
    assert len(cuts) == 1 and cuts[0] == pytest.approx(3.0, abs=0.05)
    assert (w, h) == (sp.ANALYSIS_WIDTH, 270)


# --- choosing the crop in the plan stage --------------------------------------------


def _plan_layout(
    monkeypatch: pytest.MonkeyPatch,
    short_crop: str,
    speaker: list[CropKey] | None,
    cam: Box | None = None,
) -> tuple[Layout, list[bool]]:
    """``build_layout`` for a 9:16 clip with the trackers replaced by stubs."""
    from types import SimpleNamespace

    from buckclips.config import load_settings
    from buckclips.models import ClipFormat, FacecamInfo, MediaFiles, VideoStream
    from buckclips.render import plan

    asked: list[bool] = []

    def fake_speaker(*args: object, require_people: bool, **kwargs: object) -> object:
        asked.append(require_people)
        return speaker

    monkeypatch.setattr(plan, "speaker_track", fake_speaker)
    monkeypatch.setattr(plan, "motion_track", lambda *a, **k: [CropKey(t=0.0, x=0.61)])
    monkeypatch.setattr(plan, "find_tools", lambda *a: None)
    monkeypatch.setattr(plan, "YuNetDetector", lambda: None)
    monkeypatch.setattr(plan, "cam_crop", lambda box, *a: box)
    settings = load_settings(overrides={"render": {"short_crop": short_crop}})
    ctx = SimpleNamespace(settings=settings, workspace=SimpleNamespace(path=Path),
                          warn=lambda msg: None)  # fmt: skip
    media = MediaFiles.new(audio="a.wav", proxy="proxy.mp4")
    video = VideoStream(index=0, codec="h264", width=1920, height=1080, fps=30)
    info = FacecamInfo.new(found=True, box=cam, source="manual") if cam else None
    layout = plan.build_layout(ctx, media, video, ClipFormat.SHORT_9X16,  # type: ignore[arg-type]
                               TimeRange(start=0, end=30), info)  # fmt: skip
    return layout, asked


SPEAKER_KEYS = [CropKey(t=0.0, x=0.3), CropKey(t=5.0, x=0.3), CropKey(t=5.0, x=0.7)]


def test_auto_follows_the_speaker_when_people_are_on_camera(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    layout, asked = _plan_layout(monkeypatch, "auto", SPEAKER_KEYS)
    assert layout.kind == "crop" and layout.tracking == "speaker"
    assert layout.crop_track == SPEAKER_KEYS and asked == [True]


def test_auto_follows_the_action_on_gameplay(monkeypatch: pytest.MonkeyPatch) -> None:
    layout, asked = _plan_layout(monkeypatch, "auto", None)  # no one on camera
    assert layout.tracking == "motion" and layout.crop_track[0].x == 0.61 and asked == [True]


def test_auto_keeps_the_motion_crop_under_a_facecam(monkeypatch: pytest.MonkeyPatch) -> None:
    cam = Box(x=0.75, y=0.0, w=0.25, h=0.3)
    layout, asked = _plan_layout(monkeypatch, "auto", SPEAKER_KEYS, cam=cam)
    assert layout.kind == "stacked" and layout.tracking == "motion" and asked == []


def test_speaker_mode_does_not_need_people_for_most_of_the_clip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    layout, asked = _plan_layout(monkeypatch, "speaker", SPEAKER_KEYS)
    assert layout.tracking == "speaker" and asked == [False]
    layout, _ = _plan_layout(monkeypatch, "center", SPEAKER_KEYS)
    assert layout.tracking == "center" and layout.crop_track[0].x == 0.5


def test_a_dissolve_between_cameras_is_a_cut_too() -> None:
    t = times(20, start=10.0)
    change = [1.5] * 20
    change[8] = 16.0  # a dissolve: no hard cut nearby
    change[14] = 22.0  # a hard cut FFmpeg already found
    change[4] = 7.0  # someone moving a lot: not a cut
    assert sp.soft_cuts(t, change, hard=[12.75]) == [round(10 + 8 / FPS - 0.1, 3)]
