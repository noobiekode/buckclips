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
    audio_url: str | None = None  # separate audio stream (YouTube live), if any
    is_live: bool = True
    live_status: str | None = None
    title: str = ""
    channel: str | None = None
    platform: str = ""
    page_url: str | None = None  # the live video's own page (a /live link resolves to it)


def live_format(max_height: int) -> str:
    # A muxed HLS rendition if there is one (Twitch); otherwise separate HLS video and
    # audio (YouTube live), which FFmpeg reads as two inputs from the same live edge.
    return (
        f"best[protocol^=m3u8][height<={max_height}]"
        f"/bv*[protocol^=m3u8][height<={max_height}]+ba[protocol^=m3u8]"
        f"/best[height<={max_height}]/bv*[height<={max_height}]+ba/best"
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
    url, audio_url = info.get("url"), None
    parts = info.get("requested_formats") or []
    # Two parts (video + audio) win even when yt-dlp also fills the top-level URL with
    # the video's: taking that alone silently records a stream without sound.
    if len(parts) > 1:
        video = next((f for f in parts if f.get("vcodec") not in (None, "none")), parts[0])
        # The other part is the audio; YouTube's live audio playlists often don't
        # declare their codec, so "acodec" can't be relied on.
        audio = next((f for f in parts if f is not video), None)
        url, audio_url = video.get("url"), (audio or {}).get("url")
    if not url:
        raise IngestError("yt-dlp found no playable live stream URL.")
    return LiveStream(
        media_url=str(url),
        audio_url=str(audio_url) if audio_url else None,
        headers={str(k): str(v) for k, v in (info.get("http_headers") or {}).items()},
        is_live=True,
        live_status=status,
        title=str(info.get("title") or ""),
        channel=info.get("channel") or info.get("uploader"),
        platform=str(info.get("extractor_key") or ""),
        page_url=info.get("webpage_url"),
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
