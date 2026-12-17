"""Follow whoever is talking: a 9:16 crop that cuts between speakers (ADR 0037).

Podcasts, interviews and "just chatting" streams show people, not action. A motion
crop drifts towards whoever gestures most; a centred crop cuts both hosts in half.
This tracker finds the people on camera and frames the one who is speaking:

1. **Scenes.** Most podcasts on YouTube are edited from several cameras: close-ups
   of each person and a wide shot. FFmpeg's scene score finds the hard cuts at full
   frame rate, and every scene between two cuts is tracked on its own, so a cut
   between cameras is also a cut of the crop, on the same frame.
2. **Faces.** Inside a scene, YuNet finds faces a few times a second and the
   detections are linked into *tracks* by position (people sit still on a set).
   Small or rare faces (posters, people walking past, a facecam overlay) drop out.
3. **Who is talking.** Each face is cut out on its box in two frames in a row,
   scaled to one size (so a head moving or leaning cancels out), and the change of
   its mouth area is compared with that of its eye area: talking moves the mouth
   more. Only moments inside transcript words count, so a
   listener laughing between sentences doesn't steal the shot.
4. **Shots.** The person with the most mouth movement, smoothed over about a
   second, gets the shot. A switch needs the new speaker to stay clearly ahead for
   a moment, and every shot lasts at least ``MIN_SHOT_S``: quick back-and-forth
   cutting looks broken. When everyone in a scene fits inside the 9:16 window at
   once, the window frames the group and doesn't cut.
5. **Keys.** Each shot is one crop position; a new shot is two keys at the same
   time (old and new position), which the renderer draws as a hard cut.

When no one is on camera, the caller falls back to the motion crop.
"""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from buckclips.layout.facecam import Face, FaceDetector
from buckclips.media import FFmpegTools
from buckclips.models import Box, CropKey, Word

FloatArray = NDArray[np.float64]
UInt8Array = NDArray[np.uint8]
Detections = Sequence[Sequence[tuple[Face, float]]]

VERSION = "speakers-1"  # part of the plan stage's cache key
SPEAKER_FPS = 5.0
ANALYSIS_WIDTH = 480
MIN_FACE_H = 0.08  # a speaker's face is at least this share of the frame height
MIN_PRESENCE = 0.25  # a track must be in this share of a scene's frames to count
PEOPLE_PRESENCE = 0.5  # someone must be on camera this much for a "people" clip
MIN_SHOT_S = 1.5  # shortest shot between two speaker switches
SPLIT_TOGETHER = 0.6  # a split needs both people on screen together this much
_SPLIT_FACES = 3.0  # a split band is this many face heights tall
_SPLIT_APART = 0.15  # the two people's faces are at least this far apart (width)
_SPLIT_FACE_DOWN = 0.42  # a face sits this far down its band
_LINK_DIST = 0.08  # a face this close (fraction of width) to a track continues it
_LINK_GAP_S = 3.0  # ... if the track was seen this recently
_SMOOTH_S = 1.2  # mouth movement is averaged over this window
_SWITCH_S = 0.6  # a new speaker must lead this long before the switch
_SWITCH_RATIO = 1.3  # ... by this factor over the current speaker
_SWITCH_MARGIN = 0.1  # ... plus this much (ignores small differences between quiet faces)
_LOST_S = 1.0  # a speaker unseen this long gives the shot to someone on screen
_WORD_PAD_S = 0.25  # speech counts this long around each transcript word
_GROUP_MARGIN = 0.9  # people fit together when they span this share of the window
# A frame starts a new camera shot when FFmpeg's scene score is at least
# _CUT_FLOOR and _CUT_OVER_P95 times the clip's 95th percentile. Dark podcast
# footage scores real cuts as low as 0.13 while ordinary frames stay near 0.002,
# so a fixed threshold (FFmpeg's usual 0.3) misses them.
_CUT_FLOOR = 0.08
_CUT_OVER_P95 = 10.0
_CUT_GAP_S = 0.5  # of two cuts closer than this, keep the stronger
# A dissolve between cameras changes each frame too little for a scene score but a
# lot between analysed frames: grey levels of change at least this much, and this
# many times the clip's median, start a new scene there too.
_SOFT_CUT_FLOOR = 10.0
_SOFT_CUT_OVER_MEDIAN = 4.0


@dataclass
class FaceTrack:
    """One person on camera, as a run of detections in about the same place."""

    frames: list[int] = field(default_factory=list)
    cx: list[float] = field(default_factory=list)  # fraction of width
    cy: list[float] = field(default_factory=list)  # fraction of height
    left: list[float] = field(default_factory=list)
    right: list[float] = field(default_factory=list)
    height: list[float] = field(default_factory=list)  # fraction of height
    activity: list[float] = field(default_factory=list)

    def centre(self, frames: Sequence[int] | None = None) -> float:
        """Median face centre, over ``frames`` when the track appears in them."""
        if frames:
            wanted = set(frames)
            xs = [x for f, x in zip(self.frames, self.cx, strict=True) if f in wanted]
            if xs:
                return float(np.median(xs))
        return float(np.median(self.cx))


_PATCH = 48  # faces are compared at this size, aligned on their boxes


def _face_patch(grey: UInt8Array, face: Face) -> NDArray[np.float32]:
    """The face, resized to ``_PATCH`` square and with its mean brightness removed."""
    import cv2

    h, w = grey.shape
    x0, y0 = int(max(0, face.x)), int(max(0, face.y))
    x1, y1 = int(min(w, face.x + face.w)), int(min(h, face.y + face.h))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return np.zeros((_PATCH, _PATCH), dtype=np.float32)
    patch = cv2.resize(grey[y0:y1, x0:x1], (_PATCH, _PATCH), interpolation=cv2.INTER_AREA)
    out: NDArray[np.float32] = patch.astype(np.float32)
    return out - out.mean()


def mouth_activity(prev: UInt8Array, prev_face: Face, cur: UInt8Array, face: Face) -> float:
    """How much a face's mouth moved between two grey frames, relative to the rest of it.

    Both frames are cut to the face's box and scaled to one size first, so a head
    moving or leaning (and a picture zooming) mostly cancels out. Then the change of
    the mouth area is compared with that of the eye area: about 0.9 for someone
    talking on real podcast footage, about 0.4 for someone listening.
    """
    a, b = _face_patch(prev, prev_face), _face_patch(cur, face)
    mouth = float(np.abs(b[32:46, 12:36] - a[32:46, 12:36]).mean())
    eyes = float(np.abs(b[12:24, 8:40] - a[12:24, 8:40]).mean())
    return mouth / (eyes + 1.0)


def _same_face(faces: Sequence[Face], face: Face, width: int) -> Face | None:
    """The face in ``faces`` closest to ``face``, if it is close enough to be the same."""
    best = min(faces, key=lambda f: abs(f.cx - face.cx), default=None)
    if best is None or abs(best.cx - face.cx) > _LINK_DIST * width:
        return None
    return best


def _inside(face: Face, width: int, height: int, box: Box | None) -> bool:
    if box is None:
        return False
    cx, cy = face.cx / width, face.cy / height
    return box.x <= cx <= box.x + box.w and box.y <= cy <= box.y + box.h


def _person(face: Face, width: int, height: int, exclude: Box | None) -> bool:
    return face.h / height >= MIN_FACE_H and not _inside(face, width, height, exclude)


def link_faces(
    detections: Detections,
    width: int,
    height: int,
    fps: float = SPEAKER_FPS,
    exclude: Box | None = None,
) -> list[FaceTrack]:
    """Link per-frame faces (each with its mouth activity) into tracks of people.

    Faces smaller than ``MIN_FACE_H`` or inside ``exclude`` (a facecam overlay) are
    ignored, and tracks seen in fewer than ``MIN_PRESENCE`` of the frames dropped.
    """
    tracks: list[FaceTrack] = []
    gap = max(1, round(_LINK_GAP_S * fps))
    for i, faces in enumerate(detections):
        taken: set[int] = set()
        for face, act in sorted(faces, key=lambda fa: -fa[0].h):
            if not _person(face, width, height, exclude):
                continue
            cx = face.cx / width
            best, dist = None, _LINK_DIST
            for k, tr in enumerate(tracks):
                if k in taken or i - tr.frames[-1] > gap:
                    continue
                d = abs(tr.cx[-1] - cx)
                if d < dist:
                    best, dist = k, d
            if best is None:
                tracks.append(FaceTrack())
                best = len(tracks) - 1
            taken.add(best)
            tr = tracks[best]
            tr.frames.append(i)
            tr.cx.append(cx)
            tr.cy.append(face.cy / height)
            tr.left.append(face.x / width)
            tr.right.append((face.x + face.w) / width)
            tr.height.append(face.h / height)
            tr.activity.append(act)
    n = max(1, len(detections))
    return [t for t in tracks if len(t.frames) >= max(2, MIN_PRESENCE * n)]


def people_share(
    detections: Detections, width: int, height: int, exclude: Box | None = None
) -> float:
    """Share of frames with a person on camera (a big enough face, not in ``exclude``)."""
    if not detections:
        return 0.0
    seen = sum(any(_person(f, width, height, exclude) for f, _ in faces) for faces in detections)
    return seen / len(detections)


def speech_mask(times: FloatArray, words: Sequence[Word] | None) -> NDArray[np.bool_]:
    """Frames during speech; every frame when there is no transcript."""
    if not words:
        return np.ones(times.size, dtype=bool)
    mask = np.zeros(times.size, dtype=bool)
    for w in words:
        mask |= (times >= w.start - _WORD_PAD_S) & (times <= w.end + _WORD_PAD_S)
    return mask


def _smoothed(track: FaceTrack, n: int, fps: float) -> FloatArray:
    """Rolling mean of mouth activity per frame; NaN where the face isn't seen."""
    raw = np.full(n, np.nan)
    raw[track.frames] = track.activity
    half = max(1, round(_SMOOTH_S * fps / 2))
    out = np.full(n, np.nan)
    for i in range(n):
        if not np.isnan(raw[i]):
            out[i] = float(np.nanmean(raw[max(0, i - half) : i + half + 1]))
    return out


def choose_speakers(
    tracks: Sequence[FaceTrack], speech: NDArray[np.bool_], fps: float = SPEAKER_FPS
) -> list[int]:
    """The track on screen for each frame (indices into ``tracks``)."""
    n = speech.size
    if not tracks or n == 0:
        return []
    if len(tracks) == 1:
        return [0] * n
    act = np.vstack([_smoothed(t, n, fps) for t in tracks])  # (tracks, frames)
    present = ~np.isnan(act)
    scores = np.where(present & speech[None, :], act, -1.0)
    # Start on whoever talks most in the first seconds (or, if no one does, is seen most).
    head = np.clip(scores[:, : max(1, round(3 * fps))], 0, None).sum(axis=1)
    current = int(np.argmax(head)) if head.max() > 0 else int(np.argmax(present.sum(axis=1)))
    since_switch = lead = missing = 0
    min_shot = round(MIN_SHOT_S * fps)
    need = max(1, round(_SWITCH_S * fps))
    lost = max(1, round(_LOST_S * fps))
    out = []
    for i in range(n):
        since_switch += 1
        missing = 0 if present[current, i] else missing + 1
        best = int(np.argmax(scores[:, i]))
        ahead = scores[best, i] > max(scores[current, i], 0.0) * _SWITCH_RATIO + _SWITCH_MARGIN
        lead = lead + 1 if best != current and ahead else 0
        if missing >= lost and present[:, i].any():
            # The speaker left the frame: give the shot to the liveliest face on screen.
            best = int(np.argmax(np.where(present[:, i], np.nan_to_num(act[:, i]), -np.inf)))
            current, since_switch, lead, missing = best, 0, 0, 0
        elif lead >= need and since_switch >= min_shot:
            current, since_switch, lead = best, 0, 0
        out.append(current)
    return out


def _clamp(x: float, half_width: float) -> float:
    return round(min(max(x, half_width), 1.0 - half_width), 4)


def shots_in_scene(
    times: FloatArray, tracks: Sequence[FaceTrack], speakers: Sequence[int], half_width: float
) -> list[tuple[float, float]]:
    """``(start time, crop centre)`` of each shot in one camera scene.

    The first shot starts at ``times[0]``; a switch of speaker starts a new shot
    half a frame before the first analysed frame that shows it.
    """
    if not tracks or not speakers:
        return []
    lefts = [float(np.percentile(t.left, 10)) for t in tracks]
    rights = [float(np.percentile(t.right, 90)) for t in tracks]
    if max(rights) - min(lefts) <= 2 * half_width * _GROUP_MARGIN:
        # Everyone fits in the window: frame the group, never cut.
        return [(float(times[0]), _clamp((min(lefts) + max(rights)) / 2, half_width))]
    runs: list[tuple[int, int, int]] = []  # (first frame, last frame, track)
    for i, s in enumerate(speakers):
        if runs and runs[-1][2] == s:
            runs[-1] = (runs[-1][0], i, s)
        else:
            runs.append((i, i, s))
    shots: list[tuple[float, float]] = []
    for a, b, s in runs:
        x = _clamp(tracks[s].centre(range(a, b + 1)), half_width)
        if not shots:
            shots.append((float(times[0]), x))
        elif abs(x - shots[-1][1]) >= 1e-3:
            shots.append((float(times[a]) - 0.5 / SPEAKER_FPS, x))
    return shots


def keys_from_shots(shots: Sequence[tuple[float, float]]) -> list[CropKey]:
    """Crop keys for shots: a hard cut (two keys at one time) where each one starts."""
    keys: list[CropKey] = []
    for t, x in shots:
        if keys and abs(keys[-1].x - x) < 1e-3:
            continue
        at = round(max(t, keys[-1].t if keys else 0.0), 3)
        if keys:
            keys.append(CropKey(t=at, x=keys[-1].x))
        keys.append(CropKey(t=at, x=x))
    return keys


def scenes(times: FloatArray, cuts: Sequence[float]) -> list[tuple[int, int, float]]:
    """Frame ranges ``[a, b)`` between camera cuts, each with its exact start time."""
    if times.size == 0:
        return []
    out: list[tuple[int, int, float]] = []
    a, t0 = 0, float(times[0])
    for c in sorted(c for c in cuts if times[0] < c <= times[-1]):
        b = int(np.searchsorted(times, c))
        if b > a:
            out.append((a, b, t0))
            a, t0 = b, c
    out.append((a, times.size, t0))
    return out


def frame_times(log: str, start: float) -> list[float]:
    """Source times of the analysed frames, from ``showinfo`` lines in an FFmpeg log."""
    found = re.findall(r"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*(-?[0-9.]+)", log)
    return [round(start + float(t), 3) for t in found]


def parse_cuts(log: str, start: float) -> list[float]:
    """Camera cuts in an FFmpeg log of per-frame scene scores (``metadata=print``)."""
    frames: list[tuple[float, float]] = []
    t: float | None = None
    for line in log.splitlines():
        if m := re.search(r"frame:\s*\d+\s+pts:\s*-?\d+\s+pts_time:\s*(-?[0-9.]+)", line):
            t = float(m.group(1))
        elif t is not None and (m := re.search(r"lavfi\.scene_score=([0-9.]+)", line)):
            frames.append((t, float(m.group(1))))
            t = None
    if not frames:
        return []
    scores = np.array([s for _, s in frames])
    bar = max(_CUT_FLOOR, _CUT_OVER_P95 * float(np.percentile(scores, 95)))
    cuts: list[tuple[float, float]] = []
    for ft, score in frames:
        if score < bar:
            continue
        if cuts and ft - cuts[-1][0] < _CUT_GAP_S:
            if score > cuts[-1][1]:
                cuts[-1] = (ft, score)
            continue
        cuts.append((ft, score))
    return [round(start + ft, 3) for ft, _ in cuts]


def soft_cuts(times: FloatArray, change: Sequence[float], hard: Sequence[float]) -> list[float]:
    """Dissolves between cameras: big changes between analysed frames with no hard cut.

    The cut goes half a frame before the frame that shows the new picture.
    """
    if len(change) < 2:
        return []
    bar = max(_SOFT_CUT_FLOOR, _SOFT_CUT_OVER_MEDIAN * float(np.median(change)))
    step = 1.0 / SPEAKER_FPS
    out = []
    for i in range(1, len(change)):
        t = float(times[i])
        # Analysed frames can sit up to half a step from the source frame they show,
        # so a hard cut within a step and a half is the same change.
        if change[i] >= bar and not any(abs(c - t) <= 1.5 * step for c in hard):
            out.append(round(t - step / 2, 3))
    return out


def decode_and_detect(
    tools: FFmpegTools,
    proxy: Path,
    start: float,
    end: float,
    src_w: int,
    src_h: int,
    detector: FaceDetector,
) -> tuple[FloatArray, list[list[tuple[Face, float]]], list[float], int, int]:
    """Decode ``[start, end)`` at ``SPEAKER_FPS``, find faces and the camera cuts.

    Frames are streamed one at a time, so a long clip doesn't fill memory. In the
    same pass FFmpeg scores every frame for a scene change, at full frame rate, so
    camera cuts land on the right frame.

    Returns:
        ``(times, detections, cuts, width, height)``: each analysed frame's faces
        with their mouth activity (in the analysed frame size), and the source times
        of camera cuts.
    """
    w = ANALYSIS_WIDTH
    h = max(2, round(w * src_h / src_w / 2) * 2)
    graph = (
        f"[0:v]split=2[a][b];[a]fps={SPEAKER_FPS:g},showinfo,scale={w}:{h}:flags=area[o];"
        "[b]scale=128:-2,select='gte(scene,0)',metadata=print:key=lavfi.scene_score,nullsink"
    )
    cmd = [
        str(tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "info",
        "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(proxy),
        "-filter_complex", graph, "-map", "[o]",
        # One raw frame per filtered frame: the rawvideo muxer would otherwise
        # duplicate frames to fill gaps and the frames would no longer match the
        # timestamps logged by showinfo.
        "-fps_mode", "passthrough",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
    ]  # fmt: skip
    size = w * h * 3
    detections: list[list[tuple[Face, float]]] = []
    change: list[float] = []  # mean grey change from the previous analysed frame
    prev: UInt8Array | None = None
    prev_faces: list[Face] = []
    # The log goes to a file, not a pipe: a full stderr pipe would stall FFmpeg.
    with tempfile.TemporaryFile() as log:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log) as proc:
            assert proc.stdout is not None
            while len(raw := proc.stdout.read(size)) == size:
                frame = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3)
                grey = frame.mean(axis=2).astype(np.uint8)
                faces = detector.detect(frame)
                row = []
                for f in faces:
                    before = _same_face(prev_faces, f, w)
                    act = 0.0
                    if prev is not None and before is not None:
                        act = mouth_activity(prev, before, grey, f)
                    row.append((f, act))
                detections.append(row)
                prev_faces = faces
                change.append(
                    float(np.abs(grey.astype(np.int16) - prev).mean()) if prev is not None else 0.0
                )
                prev = grey
        log.seek(0)
        text = log.read().decode("utf-8", "replace")
    cuts = parse_cuts(text, start)
    stamps = frame_times(text, start)
    if len(stamps) >= len(detections):
        times: FloatArray = np.array(stamps[: len(detections)], dtype=np.float64)
    else:  # no timestamps in the log: assume the frames start at ``start``
        times = start + np.arange(len(detections)) / SPEAKER_FPS
    cuts = sorted(cuts + soft_cuts(times, change, cuts))
    # Across a cut the "mouth movement" is the picture changing, not talking.
    for c in cuts:
        i = int(np.searchsorted(times, c))
        if i < len(detections):
            detections[i] = [(f, 0.0) for f, _ in detections[i]]
    return times, detections, cuts, w, h


def track_speakers(
    times: FloatArray,
    detections: Detections,
    cuts: Sequence[float],
    width: int,
    height: int,
    *,
    half_width: float,
    words: Sequence[Word] | None = None,
    exclude: Box | None = None,
) -> list[CropKey]:
    """Crop keys from analysed frames: each scene tracked on its own, cut on cuts."""
    speech = speech_mask(times, words)
    shots: list[tuple[float, float]] = []
    for a, b, t0 in scenes(times, cuts):
        tracks = link_faces(detections[a:b], width, height, exclude=exclude)
        found = shots_in_scene(times[a:b], tracks, choose_speakers(tracks, speech[a:b]),
                               half_width)  # fmt: skip
        if found:
            # The scene's first shot starts on the camera cut itself, frame-exact.
            shots += [(t0, found[0][1]), *found[1:]]
        # A scene with no one on camera keeps the previous shot's position.
    if not shots:
        return []
    shots[0] = (float(times[0]), shots[0][1])
    return keys_from_shots(shots)


def speaker_track(
    tools: FFmpegTools,
    proxy: Path,
    start: float,
    end: float,
    src_w: int,
    src_h: int,
    *,
    half_width: float,
    detector: FaceDetector,
    words: Sequence[Word] | None = None,
    exclude: Box | None = None,
    require_people: bool = False,
) -> list[CropKey] | None:
    """Crop keys following the speaker in ``[start, end)``, or None when no one is on camera.

    Args:
        words: Spoken words (source times); only mouth movement during speech counts.
        exclude: An overlay (the facecam) whose faces aren't people on set.
        require_people: Return None unless someone is on camera for most of the
            clip (``short_crop = "auto"`` uses it to tell a podcast from gameplay).
    """
    times, detections, cuts, w, h = decode_and_detect(tools, proxy, start, end, src_w, src_h,
                                                      detector)  # fmt: skip
    if not detections:
        return None
    if require_people and people_share(detections, w, h, exclude) < PEOPLE_PRESENCE:
        return None
    keys = track_speakers(times, detections, cuts, w, h, half_width=half_width, words=words,
                          exclude=exclude)  # fmt: skip
    return keys or None


def person_box(track: FaceTrack, width: int, height: int, aspect: float) -> Box:
    """The part of the frame a split band shows for one person: face and shoulders.

    ``width``/``height`` are the analysed frame's size, ``aspect`` the band's
    width/height, so the box has the band's shape and nothing is stretched.
    """
    h = min(float(height), _SPLIT_FACES * float(np.median(track.height)) * height)
    w = h * aspect
    if w > width:
        w, h = float(width), width / aspect
    cx, cy = track.centre() * width, float(np.median(track.cy)) * height
    x = min(max(cx - w / 2, 0.0), width - w)
    y = min(max(cy - _SPLIT_FACE_DOWN * h, 0.0), height - h)

    # Rounded down, so the box never pokes past the frame's edge.
    def frac(v: float, of: int) -> float:
        return math.floor(v / of * 10000) / 10000

    return Box(x=frac(x, width), y=frac(y, height), w=frac(w, width), h=frac(h, height))


def two_people(
    detections: Detections,
    width: int,
    height: int,
    aspect: float,
    exclude: Box | None = None,
) -> list[Box] | None:
    """The two people on screen together for most of the clip, left first, for a split.

    None when there aren't two: one person, an edited multi-camera video that mostly
    shows close-ups, or faces too close together to give each a band.
    """
    n = max(1, len(detections))
    tracks = sorted(
        (t for t in link_faces(detections, width, height, exclude=exclude)
         if len(t.frames) >= SPLIT_TOGETHER * n),
        key=lambda t: -len(t.frames),
    )[:2]  # fmt: skip
    if len(tracks) < 2:
        return None
    tracks.sort(key=lambda t: t.centre())
    if tracks[1].centre() - tracks[0].centre() < _SPLIT_APART:
        return None
    if len(set(tracks[0].frames) & set(tracks[1].frames)) < SPLIT_TOGETHER * n:
        return None
    return [person_box(t, width, height, aspect) for t in tracks]


def split_people(
    tools: FFmpegTools,
    proxy: Path,
    start: float,
    end: float,
    src_w: int,
    src_h: int,
    *,
    aspect: float,
    detector: FaceDetector,
    exclude: Box | None = None,
) -> list[Box] | None:
    """Boxes for a split layout of ``[start, end)``, or None if two people aren't on screen."""
    _, detections, _, w, h = decode_and_detect(tools, proxy, start, end, src_w, src_h, detector)
    return two_people(detections, w, h, aspect, exclude)
