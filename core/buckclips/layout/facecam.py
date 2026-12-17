"""Find a streamer's facecam overlay (ADR 0018, 0025).

A facecam is a webcam picture composited over the game, usually a rectangle near a
corner, often with a border. We look for it on the analysis proxy using three cues:

1. **Stable face.** YuNet faces are found in frames sampled across the stream. A
   facecam face stays in about the same place; faces in the game (cutscenes) move.
   Faces bigger than ~35 % of the frame height mean a full-screen camera (a "just
   chatting" layout), which isn't an overlay.
2. **Persistent border.** Game pixels change from sample to sample; the overlay's
   frame doesn't. Edges present in most samples are "persistent". From the face
   outwards, the nearest persistent line on each side is the cam's border. A side
   with no border found uses the face size, or the frame edge if it's close.
3. **Corner prior.** Overlays sit near corners; a box touching a corner region is
   trusted more.

The detector is behind a small protocol, so tests can inject faces and other
detectors (MediaPipe, Apple Vision) can plug in later.
"""

from __future__ import annotations

import itertools
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from buckclips.media import FFmpegTools
from buckclips.models import Box

UInt8Array = NDArray[np.uint8]

MODEL_FILE = "face_detection_yunet_2023mar.onnx"
_SCORE = 0.75  # YuNet confidence for a face
_MAX_FACE_H = 0.35  # bigger faces are a full-screen camera, not an overlay
_FULL_SPAN = 0.9  # a cam region this tall (or wide) is a camera shot, not an overlay
_MIN_FACE_H = 0.03
_STABLE_TOL = 0.05  # face centres within 5 % of the frame agree
_MIN_STABLE_SHARE = 0.35  # the facecam face must be in this share of usable samples
_PERSIST = 0.6  # an edge pixel present in this share of samples is "persistent"
_LINE_SCORE = 0.45  # share of a border line's pixels that must be persistent
_SNAP = 0.06  # a box within 6 % of a frame edge is snapped to it
# Mean grey-level change between samples below which a "face" is a still image.
_STILL_IMAGE_DIFF = 2.0
# A pixel whose grey level varies less than this across samples is "static" (room
# background), and a strip this static extends the cam box.
_STATIC_STD = 14.0
_STATIC_SHARE = 0.5
_GRAPHIC_STD = 0.8  # below this a pixel is a still graphic, not camera picture


@dataclass(frozen=True)
class Face:
    x: float  # pixels in the analysed frame
    y: float
    w: float
    h: float
    score: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


class FaceDetector(Protocol):
    def detect(self, frame_bgr: UInt8Array) -> list[Face]: ...


class YuNetDetector:
    """OpenCV's YuNet face detector with the bundled model (MIT, OpenCV Zoo)."""

    def __init__(self, score: float = _SCORE) -> None:
        import cv2

        # The DNN module warns about compute targets on every create; keep errors only.
        logging = getattr(getattr(cv2, "utils", None), "logging", None)
        if logging is not None:
            logging.setLogLevel(logging.LOG_LEVEL_ERROR)
        model = str(resources.files("buckclips").joinpath(f"assets/models/{MODEL_FILE}"))
        self._cv2 = cv2
        self._det = cv2.FaceDetectorYN.create(model, "", (320, 320), score)

    def detect(self, frame_bgr: UInt8Array) -> list[Face]:
        h, w = frame_bgr.shape[:2]
        self._det.setInputSize((w, h))
        _, faces = self._det.detect(frame_bgr)
        if faces is None:
            return []
        return [Face(float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[14]))
                for f in faces]  # fmt: skip


def read_frames(
    tools: FFmpegTools, video: Path, times: Sequence[float], width: int, height: int
) -> list[tuple[float, UInt8Array]]:
    """Decode single frames at ``times`` as BGR arrays (missing ones are skipped)."""
    frames = []
    for t in times:
        cmd = [
            str(tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error",
            "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
            "-vf", f"scale={width}:{height}", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
        ]  # fmt: skip
        raw = subprocess.run(cmd, capture_output=True, check=False).stdout
        if len(raw) >= width * height * 3:
            frames.append((t, np.frombuffer(raw[: width * height * 3], dtype=np.uint8)
                           .reshape(height, width, 3)))  # fmt: skip
    return frames


def sample_times(duration: float, n: int) -> list[float]:
    """``n`` times spread over the source, skipping intros and outros."""
    lo, hi = duration * 0.03, duration * 0.97
    if n <= 1 or hi <= lo:
        return [duration / 2]
    return [lo + (hi - lo) * i / (n - 1) for i in range(n)]


def persistent_edges(frames: Sequence[UInt8Array]) -> NDArray[np.float64]:
    """Share of frames in which each pixel is an edge (0..1)."""
    import cv2

    acc: NDArray[np.float64] | None = None
    for f in frames:
        gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        edges = (cv2.Canny(gray, 60, 160) > 0).astype(np.float64)
        # Thicken by one pixel: compression shifts a border's edge by a pixel or so.
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8)).astype(np.float64)
        acc = edges if acc is None else acc + edges
    assert acc is not None
    result: NDArray[np.float64] = acc / len(frames)
    return result


def _usable(frame: UInt8Array) -> bool:
    # Near-black frames (fades, BRB, loading) say nothing about the layout.
    return float(frame.mean()) > 12.0


def is_live_face(face: Face, frames: Sequence[UInt8Array], hits: Sequence[int]) -> bool:
    """Whether a recurring face is a live camera rather than a still image.

    Logos, avatars and emotes in a chat overlay are pixel-identical in every sample;
    a webcam face never is (movement, blinking, lighting, sensor noise).
    """
    x0, y0 = max(0, int(face.x)), max(0, int(face.y))
    x1, y1 = x0 + max(2, int(face.w)), y0 + max(2, int(face.h))
    crops = [frames[i][y0:y1, x0:x1].astype(np.float64) for i in hits]
    crops = [c for c in crops if c.size and c.shape == crops[0].shape]
    if len(crops) < 2:
        return False
    diffs = [float(np.abs(a - b).mean()) for a, b in itertools.pairwise(crops)]
    return float(np.median(diffs)) > _STILL_IMAGE_DIFF


def stable_face(
    per_frame: Sequence[list[Face]], w: int, h: int, frames: Sequence[UInt8Array] | None = None
) -> tuple[Face, int] | None:
    """The live face that recurs in about the same place, and how many frames it's in.

    With ``frames``, faces that never change between samples (logos, avatars) are
    skipped.
    """
    candidates = [f for faces in per_frame for f in faces
                  if _MIN_FACE_H * h <= f.h <= _MAX_FACE_H * h]  # fmt: skip
    candidates.sort(key=lambda f: -f.score)
    best: tuple[Face, int] | None = None
    rejected: list[Face] = []
    for c in candidates:
        if any(abs(r.cx - c.cx) < _STABLE_TOL * w and abs(r.cy - c.cy) < _STABLE_TOL * h
               for r in rejected):  # fmt: skip
            continue
        hits = [i for i, faces in enumerate(per_frame)
                if any(abs(f.cx - c.cx) < _STABLE_TOL * w and abs(f.cy - c.cy) < _STABLE_TOL * h
                       for f in faces)]  # fmt: skip
        if best is not None and len(hits) <= best[1]:
            continue
        if frames is not None and not is_live_face(c, frames, hits):
            rejected.append(c)
            continue
        best = (c, len(hits))
    return best


def _scan(profile: NDArray[np.float64], start: int, stop: int, step: int) -> int | None:
    for i in range(start, stop, step):
        if profile[i] >= _LINE_SCORE:
            return i
    return None


def grow_box(face: Face, persist: NDArray[np.float64]) -> tuple[tuple[int, int, int, int], int]:
    """Cam rectangle around a face from persistent border lines.

    Returns:
        ``((x0, y0, x1, y1), sides_with_border)`` in pixels.
    """
    h, w = persist.shape
    edges = persist >= _PERSIST
    reach_x, reach_y = int(face.w * 3), int(face.h * 3)
    # Rows/columns are scored only over the span the cam could cover, so long HUD
    # lines elsewhere on screen don't count.
    y_lo, y_hi = max(0, int(face.y - face.h * 2)), min(h, int(face.y + face.h * 3))
    x_lo, x_hi = max(0, int(face.x - face.w * 2.5)), min(w, int(face.x + face.w * 3.5))
    cols = edges[y_lo:y_hi].mean(axis=0)
    rows = edges[:, x_lo:x_hi].mean(axis=1)
    fx0, fy0 = int(face.x), int(face.y)
    fx1, fy1 = int(face.x + face.w), int(face.y + face.h)
    found = 0
    left = _scan(cols, fx0 - 2, max(-1, fx0 - reach_x), -1)
    right = _scan(cols, fx1 + 2, min(w, fx1 + reach_x), 1)
    top = _scan(rows, fy0 - 2, max(-1, fy0 - reach_y), -1)
    bottom = _scan(rows, fy1 + 2, min(h, fy1 + reach_y), 1)
    found = sum(v is not None for v in (left, right, top, bottom))
    # Without a border, a webcam frame is roughly 16:9 around a head-and-shoulders face.
    x0 = left if left is not None else int(face.cx - face.w * 1.6)
    x1 = right if right is not None else int(face.cx + face.w * 1.6)
    y0 = top if top is not None else int(face.y - face.h * 0.6)
    y1 = bottom if bottom is not None else int(face.y + face.h * 1.6)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    # Snap to frame edges that are nearly touched (overlays are often flush).
    if x0 < _SNAP * w:
        x0 = 0
    if y0 < _SNAP * h:
        y0 = 0
    if x1 > (1 - _SNAP) * w:
        x1 = w
    if y1 > (1 - _SNAP) * h:
        y1 = h
    return (x0, y0, x1, y1), found


def grow_static(face: Face, frames: Sequence[UInt8Array]) -> tuple[int, int, int, int] | None:
    """Cam rectangle grown from the face over pixels that don't change between samples.

    Samples are minutes apart, so gameplay changes completely between them while the
    room behind the streamer doesn't. Near-black pixels are ignored (counted as
    changing): dark game scenes are "static" too and would leak the box into them.
    """
    if len(frames) < 3:
        return None
    gray = np.stack([f.mean(axis=2) for f in frames])
    h, w = gray.shape[1:]
    std = gray.std(axis=0)
    # "Room" pixels change a little (camera noise, compression, lighting) but much less
    # than gameplay. Pixels that never change at all are graphics (a sponsor logo, a
    # HUD, the overlay frame) and must not extend the box; nor must near-black pixels,
    # which stay black through dark game scenes.
    static = (std < _STATIC_STD) & (std > _GRAPHIC_STD) & (np.median(gray, axis=0) > 25)
    # The streamer moves, so their head and body are never "static"; judge strips
    # only on the pixels around them (the room), or growth stops at the shoulders.
    care = np.ones((h, w), dtype=bool)
    px0, px1 = int(face.x - face.w * 1.0), int(face.x + face.w * 2.0)
    py0, py1 = max(0, int(face.y - face.h * 0.6)), min(h, int(face.y + face.h * 4.0))
    care[py0:py1, max(0, px0) : max(0, px1)] = False

    def strip_ok(ys: slice, xs: slice) -> bool:
        considered = care[ys, xs]
        n = int(considered.sum())
        return n == 0 or float(static[ys, xs][considered].sum()) / n >= _STATIC_SHARE

    x0, y0 = int(face.x - face.w * 0.3), int(face.y - face.h * 0.3)
    x1, y1 = int(face.x + face.w * 1.3), int(face.y + face.h * 1.3)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    sx, sy = max(1, w // 160), max(1, h // 90)  # grow in ~0.6-1 % steps
    grew = True
    while grew:
        grew = False
        if x0 - sx >= 0 and strip_ok(slice(y0, y1), slice(x0 - sx, x0)):
            x0 -= sx
            grew = True
        if x1 + sx <= w and strip_ok(slice(y0, y1), slice(x1, x1 + sx)):
            x1 += sx
            grew = True
        if y0 - sy >= 0 and strip_ok(slice(y0 - sy, y0), slice(x0, x1)):
            y0 -= sy
            grew = True
        if y1 + sy <= h and strip_ok(slice(y1, y1 + sy), slice(x0, x1)):
            y1 += sy
            grew = True
    return x0, y0, x1, y1


def _snap(box: tuple[int, int, int, int], w: int, h: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = box
    # Overlays are often flush with the frame edge; close counts as touching.
    return (
        0 if x0 < _SNAP * w else x0,
        0 if y0 < _SNAP * h else y0,
        w if x1 > (1 - _SNAP) * w else x1,
        h if y1 > (1 - _SNAP) * h else y1,
    )


def near_corner(box: tuple[int, int, int, int], w: int, h: int) -> bool:
    x0, y0, x1, y1 = box
    horiz = x0 < 0.2 * w or x1 > 0.8 * w
    vert = y0 < 0.25 * h or y1 > 0.75 * h
    return horiz and vert


@dataclass(frozen=True)
class Detection:
    box: Box | None
    confidence: float
    face: Box | None
    sides_with_border: int
    frames_with_face: int
    frames_used: int
    reason: str


def detect_facecam(
    frames: Sequence[UInt8Array], detector: FaceDetector
) -> tuple[Detection, list[list[Face]]]:
    """Detect a facecam overlay in sampled frames.

    Returns:
        The detection and the faces found per usable frame (for the debug image).
    """
    usable = [f for f in frames if _usable(f)]
    if len(usable) < 3:
        return Detection(None, 0.0, None, 0, 0, len(usable), "too few usable frames"), []
    h, w = usable[0].shape[:2]
    per_frame = [detector.detect(f) for f in usable]
    found = stable_face(per_frame, w, h, usable)
    if found is None:
        big = any(f.h > _MAX_FACE_H * h for faces in per_frame for f in faces)
        reason = "only a full-screen camera face" if big else "no face found"
        return Detection(None, 0.0, None, 0, 0, len(usable), reason), per_frame
    face, support = found
    share = support / len(usable)
    face_box = Box.from_pixels(face.x, face.y, face.w, face.h, w, h)
    if share < _MIN_STABLE_SHARE:
        return Detection(None, round(share, 2), face_box, 0, support, len(usable),
                         "no face stays in one place"), per_frame  # fmt: skip
    tol_x, tol_y = _STABLE_TOL * w, _STABLE_TOL * h
    hit_frames = [usable[i] for i, faces in enumerate(per_frame)
                  if any(abs(f.cx - face.cx) < tol_x and abs(f.cy - face.cy) < tol_y
                         for f in faces)]  # fmt: skip
    persist = persistent_edges(usable)
    (x0, y0, x1, y1), sides = grow_box(face, persist)
    grown = grow_static(face, hit_frames)
    if grown is not None:
        # The room region outlines the cam better than border lines, which stop at
        # lines in the room behind the streamer. Border lines are the fallback when
        # there are too few samples to tell room from gameplay.
        x0, y0, x1, y1 = grown
        x0, y0, x1, y1 = _snap((x0, y0, x1, y1), w, h)
    corner = near_corner((x0, y0, x1, y1), w, h)
    # Confidence: how often the face is there, plus border and corner evidence.
    confidence = min(1.0, 0.5 * share + 0.1 * sides + (0.1 if corner else 0.0))
    box = Box.from_pixels(x0, y0, x1 - x0, y1 - y0, w, h)
    why_not = not_an_overlay(box)
    if why_not is not None:
        return Detection(None, round(confidence, 2), face_box, sides, support, len(usable),
                         why_not), per_frame  # fmt: skip
    return Detection(box, round(confidence, 2), face_box, sides, support, len(usable),
                     "found"), per_frame  # fmt: skip


def not_an_overlay(box: Box) -> str | None:
    """Why a camera region can't be a facecam over a game, or None if it can be.

    An overlay sits on top of the game, so it never covers most of the frame or
    runs its full height. A region that does is a camera shot (a podcast or an
    interview filmed in close-up), which the speaker crop frames instead.
    """
    if box.w * box.h > 0.5:
        return "the camera covers most of the frame"
    if box.h >= _FULL_SPAN or box.w >= _FULL_SPAN:
        return "the camera spans the whole frame: a camera shot, not an overlay"
    return None


def face_in_box(faces: Sequence[Face], box: Box, w: int, h: int) -> bool:
    """Whether any face's centre lies inside ``box`` (normalised)."""
    return any(box.x <= f.cx / w <= box.x + box.w and box.y <= f.cy / h <= box.y + box.h
               for f in faces)  # fmt: skip
