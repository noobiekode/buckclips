"""Read media facts with ffprobe."""

from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from buckclips.media.tools import FFmpegTools, MediaToolError
from buckclips.models import AudioStream, MediaInfo, VideoStream

_SECONDARY_DISPOSITIONS = ("comment", "dub", "visual_impaired", "hearing_impaired")
_SECONDARY_TITLE_WORDS = ("commentary", "description", "descriptive", "dub")


def _rate(value: str | None) -> float:
    if not value or value in ("0/0", "N/A"):
        return 0.0
    try:
        return float(Fraction(value))
    except (ValueError, ZeroDivisionError):
        return 0.0


def _rotation(stream: dict[str, Any]) -> int:
    # Newer ffprobe reports rotation in side data; older builds used a tag.
    for side in stream.get("side_data_list", []):
        if "rotation" in side:
            return round(float(side["rotation"])) % 360
    tag = stream.get("tags", {}).get("rotate")
    return int(tag) % 360 if tag else 0


def _video(stream: dict[str, Any]) -> VideoStream:
    rotation = _rotation(stream)
    width, height = int(stream.get("width", 0)), int(stream.get("height", 0))
    if rotation in (90, 270):
        # Phone footage stores landscape pixels plus a rotation flag; layout math
        # must use what the viewer sees.
        width, height = height, width
    nominal = _rate(stream.get("r_frame_rate"))
    average = _rate(stream.get("avg_frame_rate")) or nominal
    return VideoStream(
        index=int(stream["index"]),
        codec=str(stream.get("codec_name", "unknown")),
        width=width,
        height=height,
        fps=round(average, 3),
        rotation=rotation,
        # A >1% gap between nominal and average rate is the cheap VFR tell.
        variable_frame_rate=bool(nominal and average and abs(nominal - average) / nominal > 0.01),
    )


def _audio(stream: dict[str, Any]) -> AudioStream:
    tags = stream.get("tags", {})
    disposition = stream.get("disposition", {})
    title = tags.get("title")
    secondary = any(disposition.get(k) for k in _SECONDARY_DISPOSITIONS) or bool(
        title and any(w in title.lower() for w in _SECONDARY_TITLE_WORDS)
    )
    return AudioStream(
        index=int(stream["index"]),
        codec=str(stream.get("codec_name", "unknown")),
        channels=int(stream.get("channels", 0)),
        sample_rate=int(stream.get("sample_rate", 0)),
        language=tags.get("language"),
        title=title,
        is_default=bool(disposition.get("default")),
        is_secondary=secondary,
    )


def probe_media(tools: FFmpegTools, path: Path) -> MediaInfo:
    """Describe a media file.

    Args:
        tools: Resolved ffmpeg tools.
        path: Media file to inspect.

    Returns:
        Duration, primary video stream (if any) and all audio streams.

    Raises:
        MediaToolError: ffprobe failed or the file has no duration.
    """
    cmd = [
        str(tools.ffprobe),
        "-v", "error",
        "-print_format", "json",
        "-show_format", "-show_streams",
        str(path),
    ]  # fmt: skip
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120)
    if proc.returncode != 0:
        raise MediaToolError(f"ffprobe failed for {path}", proc.stderr.strip())
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])

    videos = [
        s
        for s in streams
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
    ]
    audios = [s for s in streams if s.get("codec_type") == "audio"]

    duration = float(fmt.get("duration") or 0.0)
    if duration <= 0:
        # Some containers (raw streams, live captures) only report per-stream durations.
        durations = [float(s["duration"]) for s in streams if s.get("duration")]
        duration = max(durations, default=0.0)
    if duration <= 0:
        raise MediaToolError(f"could not determine duration of {path}")

    return MediaInfo(
        path=str(path),
        duration=duration,
        format_name=str(fmt.get("format_name", "unknown")),
        size_bytes=int(fmt["size"]) if fmt.get("size") else None,
        video=_video(videos[0]) if videos else None,
        audio=[_audio(s) for s in audios],
    )
