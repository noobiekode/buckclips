"""Derive analysis media (audio WAV, low-res proxy) from a full-quality file."""

from __future__ import annotations

import sys
from pathlib import Path

from buckclips.media import FFmpegTools, run_ffmpeg
from buckclips.models import MediaInfo, TimeRange

ANALYSIS_SAMPLE_RATE = 16_000  # what Whisper-family models expect; plenty for loudness
PROXY_MAX_FPS = 30  # motion/scene analysis doesn't need 60 fps; halves decode cost


def cut_args(part: TimeRange | None) -> list[str]:
    """Input options that read only ``part`` of a file (frame-accurate when transcoding)."""
    if part is None:
        return []
    return ["-ss", f"{part.start:.3f}", "-t", f"{part.duration:.3f}"]


def extract_audio(
    tools: FFmpegTools, src: Path, dst: Path, info: MediaInfo, part: TimeRange | None = None
) -> None:
    """Write the main audio track (or just ``part`` of it) as 16 kHz mono 16-bit WAV.

    WAV (not FLAC/AAC) so signal analysis can memory-map it without a decoder. A 6 h
    stream is ~690 MB, which is acceptable for a working file.

    Raises:
        ValueError: The file has no audio stream.
    """
    stream = info.main_audio()
    if stream is None:
        raise ValueError(f"{src} has no audio stream")
    run_ffmpeg(
        tools,
        [
            *cut_args(part),
            "-i", str(src),
            "-map", f"0:{stream.index}",  # explicit track: never a commentary/dub track
            "-vn", "-ac", "1", "-ar", str(ANALYSIS_SAMPLE_RATE),
            "-c:a", "pcm_s16le", str(dst),
        ],
    )  # fmt: skip


def proxy_video_args(tools: FFmpegTools) -> list[str]:
    """Encoder arguments for the proxy: fast to write and to decode, quality secondary.

    x264 ultrafast is the best fit. An LGPL ffmpeg build has no
    x264: VideoToolbox on a Mac, else OpenH264, else MPEG-4 Part 2.
    """
    enc = tools.encoders
    if "libx264" in enc:
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p"]
    if sys.platform == "darwin" and "h264_videotoolbox" in enc:
        return ["-c:v", "h264_videotoolbox", "-q:v", "40", "-allow_sw", "1", "-pix_fmt", "yuv420p"]
    if "libopenh264" in enc:
        return ["-c:v", "libopenh264", "-b:v", "1500k", "-pix_fmt", "yuv420p"]
    return ["-c:v", "mpeg4", "-q:v", "6", "-pix_fmt", "yuv420p"]


def make_proxy(
    tools: FFmpegTools,
    src: Path,
    dst: Path,
    info: MediaInfo,
    *,
    height: int,
    part: TimeRange | None = None,
) -> None:
    """Transcode a small, silent analysis proxy (≤ ``height`` px, ≤ 30 fps), of ``part``.

    Speed matters more than quality here: ultrafast x264 at CRF 30 keeps a 6 h 480p
    proxy around 1–2 GB and decodes quickly for every later analysis pass.
    """
    if info.video is None:
        raise ValueError(f"{src} has no video stream")
    target_h = min(height, info.video.height)
    fps = min(PROXY_MAX_FPS, info.video.fps or PROXY_MAX_FPS)
    args: list[str] = []
    if sys.platform == "darwin":
        # Hardware decode of the (often 1080p60) source is the expensive half of
        # this step; ffmpeg falls back to software decode if VideoToolbox can't.
        args += ["-hwaccel", "videotoolbox"]
    args += [
        *cut_args(part),
        "-i", str(src),
        "-map", f"0:{info.video.index}", "-an", "-sn", "-dn",
        # scale=-2 keeps aspect ratio with an even width (required by yuv420p)
        "-vf", f"scale=-2:{target_h},fps={fps:g}",
        *proxy_video_args(tools),
        "-g", str(int(fps * 2)),
        str(dst),
    ]  # fmt: skip
    run_ffmpeg(tools, args)
