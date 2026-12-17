"""The ``layout`` stage: find the facecam once per source (ADR 0025).

Writes ``facecam.json`` and ``facecam_debug.jpg`` (a sampled frame with the faces in
green and the facecam box in yellow), so a wrong detection is easy to see and fix
with ``--facecam x,y,w,h`` (or ``--facecam none``).
"""

from __future__ import annotations

import json
from pathlib import Path

from buckclips.layout.facecam import (
    Face,
    UInt8Array,
    YuNetDetector,
    detect_facecam,
    read_frames,
    sample_times,
)
from buckclips.media import find_tools
from buckclips.models import Box, FacecamInfo, MediaFiles
from buckclips.pipeline import Stage, StageContext, read_model, write_model

FACECAM_JSON = "facecam.json"
FACECAM_DEBUG = "facecam_debug.jpg"
OVERRIDE = "inputs/facecam_override.json"  # written by the front-end (--facecam)
SAMPLES = 24
DETECTOR_VERSION = "yunet-2023mar-2"  # -2: full-height regions are not overlays


def parse_facecam_arg(
    value: str, width: int | None = None, height: int | None = None
) -> dict[str, object]:
    """Parse ``--facecam``: ``none``, or ``x,y,w,h`` as fractions or source pixels.

    Raises:
        ValueError: Not four numbers, or pixels given without the source size.
    """
    if value.strip().lower() in ("none", "off", "no"):
        return {"disabled": True}
    parts = [float(p) for p in value.replace(" ", "").split(",")]
    if len(parts) != 4:
        raise ValueError("--facecam needs x,y,w,h (fractions like 0.7,0,0.3,0.3, or pixels)")
    if all(p <= 1 for p in parts):
        box = Box(x=parts[0], y=parts[1], w=parts[2], h=parts[3])
    else:
        if not width or not height:
            raise ValueError("pixel coordinates need the source size; use fractions instead")
        box = Box.from_pixels(parts[0], parts[1], parts[2], parts[3], width, height)
    return {"box": box.model_dump()}


def set_facecam_override(workspace_root: Path, value: str | None) -> None:
    """Record ``--facecam`` for a project (``auto`` or None removes the override).

    Pixel coordinates are converted with the analysed source size when known.

    Raises:
        ValueError: The value can't be parsed.
    """
    path = workspace_root / OVERRIDE
    if value is None:
        return
    if value.strip().lower() == "auto":
        path.unlink(missing_ok=True)
        return
    width = height = None
    media_path = workspace_root / "media.json"
    if media_path.exists():
        media = read_model(media_path, MediaFiles)
        info = media.source_media or media.proxy_media
        if info is not None and info.video is not None:
            width, height = info.video.width, info.video.height
    data = parse_facecam_arg(value, width, height)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def _debug_image(path: str, frame: UInt8Array, faces: list[Face], box: Box | None) -> None:
    import cv2

    img = frame.copy()
    h, w = img.shape[:2]
    for f in faces:
        cv2.rectangle(img, (int(f.x), int(f.y)), (int(f.x + f.w), int(f.y + f.h)),
                      (0, 220, 0), 2)  # fmt: skip
    if box is not None:
        x, y, bw, bh = box.to_pixels(w, h)
        cv2.rectangle(img, (x, y), (x + bw - 1, y + bh - 1), (0, 215, 255), 3)
        cv2.putText(img, "facecam", (x + 4, y + bh - 8 if y + bh > 30 else y + 22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 215, 255), 2)  # fmt: skip
    cv2.imwrite(path, img)


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    media = read_model(ws.path("media.json"), MediaFiles)
    out = ws.path(FACECAM_JSON)
    override = ws.path(OVERRIDE)
    if override.exists():
        data = json.loads(override.read_text())
        if data.get("disabled"):
            write_model(out, FacecamInfo.new(found=False, source="none",
                                             reason="disabled with --facecam none"))  # fmt: skip
        else:
            manual = FacecamInfo.new(found=True, source="manual", confidence=1.0,
                                     box=Box(**data["box"]), reason="set by --facecam")  # fmt: skip
            write_model(out, manual)
        return

    info = media.proxy_media
    if media.proxy is None or info is None or info.video is None:
        write_model(out, FacecamInfo.new(found=False, reason="no video to analyse"))
        return
    tools = find_tools(ctx.settings.paths.ffmpeg, ctx.settings.paths.ffprobe)
    vw, vh = info.video.width, info.video.height
    ctx.progress(0.1, "sampling frames")
    frames = read_frames(tools, ws.path(media.proxy), sample_times(info.duration, SAMPLES),
                         vw, vh)  # fmt: skip
    ctx.progress(0.4, "looking for a facecam")
    try:
        detection, per_frame = detect_facecam([f for _, f in frames], YuNetDetector())
    except Exception as exc:  # optional feature: never fail the run (AGENTS.md rule 5)
        ctx.warn(f"facecam detection failed ({exc}); clips use the plain crop")
        write_model(out, FacecamInfo.new(found=False, reason=f"detector error: {exc}"))
        return
    debug = None
    usable = [f for _, f in frames if float(f.mean()) > 12.0]
    if usable:
        # Show the frame where the detected face appears (or the middle one).
        pick = next((i for i, faces in enumerate(per_frame) if faces), len(usable) // 2)
        _debug_image(str(ws.path(FACECAM_DEBUG)), usable[pick],
                     per_frame[pick] if per_frame else [], detection.box)  # fmt: skip
        debug = FACECAM_DEBUG
    write_model(
        out,
        FacecamInfo.new(
            found=detection.box is not None,
            box=detection.box,
            confidence=detection.confidence,
            face=detection.face,
            sides_with_border=detection.sides_with_border,
            frames_with_face=detection.frames_with_face,
            frames_used=detection.frames_used,
            reason=detection.reason,
            debug_image=debug,
        ),
    )


LAYOUT = Stage(
    name="layout",
    run=_run,
    inputs=("media.json", OVERRIDE),
    outputs=(FACECAM_JSON,),
    extra_key=lambda settings: {"detector": DETECTOR_VERSION, "samples": SAMPLES},
)
