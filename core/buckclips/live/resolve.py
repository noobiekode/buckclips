"""Find the media URL of a live stream with yt-dlp (ADR 0027).

Live HLS URLs expire (YouTube's after a few hours), so the recorder calls this again
after every reconnect. Metadata only: nothing is downloaded here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from buckclips.config import Settings
from buckclips.ingest.errors import IngestError
from buckclips.ingest.ytdlp import _friendly_error, _QuietLogger, base_options


@dataclass(frozen=True)
class LiveStream:
    """Where to read a live stream from, and what it is."""

    media_url: str
    headers: dict[str, str] = field(default_factory=dict)
    is_live: bool = True
    live_status: str | None = None
    title: str = ""
    channel: str | None = None
    platform: str = ""


def live_format(max_height: int) -> str:
    # One muxed HLS rendition: FFmpeg can stream-copy it as is. Separate DASH video and
    # audio would need two inputs kept in sync for hours.
    return (
        f"best[protocol^=m3u8][height<={max_height}]/best[protocol^=m3u8]"
        f"/best[height<={max_height}]/best"
    )


def stream_from_info(info: dict[str, Any]) -> LiveStream:
    """Map yt-dlp's info dict to a :class:`LiveStream` (raises if not live)."""
    status = info.get("live_status")
    if status == "is_upcoming":
        raise IngestError("This stream hasn't started yet.",
                          hint="Start buckclips live when the stream is on.")  # fmt: skip
    if status not in ("is_live", None) or not info.get("is_live", status == "is_live"):
        raise IngestError(
            "This isn't a live stream (or it has ended).",
            hint="For VODs and finished streams use `buckclips run <url>`.",
        )
    url = info.get("url")
    if not url:
        raise IngestError("yt-dlp found no playable live stream URL.")
    return LiveStream(
        media_url=str(url),
        headers={str(k): str(v) for k, v in (info.get("http_headers") or {}).items()},
        is_live=True,
        live_status=status,
        title=str(info.get("title") or ""),
        channel=info.get("channel") or info.get("uploader"),
        platform=str(info.get("extractor_key") or ""),
    )


def resolve_live(url: str, settings: Settings) -> LiveStream:
    """Resolve a YouTube/Twitch live URL to a media URL FFmpeg can read.

    Raises:
        IngestError: Not live, not started, not supported, or yt-dlp failed.
    """
    import yt_dlp

    opts = {
        **base_options(settings),
        "logger": _QuietLogger(),
        "skip_download": True,
        "format": live_format(settings.ingest.max_height),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.sanitize_info(ydl.extract_info(url, download=False))
    except yt_dlp.utils.DownloadError as exc:
        raise _friendly_error(exc) from exc
    if not isinstance(info, dict):
        raise IngestError("yt-dlp returned no information for this URL.")
    return stream_from_info(info)
