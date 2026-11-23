"""FFmpeg/ffprobe discovery, media probing, encoder detection and filter escaping.

Public interface::

    from buckclips.media import find_tools, probe_media, select_encoder, escape_filter_value
"""

from buckclips.media.encoders import EncoderChoice, probe_encoder, select_encoder
from buckclips.media.escape import escape_filter_value
from buckclips.media.probe import probe_media
from buckclips.media.tools import (
    FFmpegTools,
    MediaToolError,
    find_tools,
    run_ffmpeg,
    run_ffmpeg_progress,
)

__all__ = [
    "EncoderChoice",
    "FFmpegTools",
    "MediaToolError",
    "escape_filter_value",
    "find_tools",
    "probe_encoder",
    "probe_media",
    "run_ffmpeg",
    "run_ffmpeg_progress",
    "select_encoder",
]
