"""yt-dlp integration: metadata extraction and downloads in a killable child process.

Why a child process: yt-dlp's ranged and live downloads go through its FFmpeg
downloader, which neither reports progress nor honours cancellation from hooks. A
separate process can always be terminated, so Ctrl+C (and, later, server job
cancellation) works for every download type.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import queue
import shutil
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from buckclips.config import Settings
from buckclips.ingest.errors import IngestError
from buckclips.models import Chapter, HeatmapPoint, LiveStatus, SourceInfo, SourceKind

log = logging.getLogger(__name__)

ProgressFn = Callable[[float | None, str], None]

# URL shapes that are collections, not a single video. Rejected before extraction:
# a channel URL can tie up a worker for many minutes enumerating videos.
_COLLECTION_TYPES = ("playlist", "multi_video")


class _QuietLogger:
    """Route yt-dlp's chatter to our logger instead of stdout."""

    def debug(self, msg: str) -> None:
        log.debug(msg)

    def info(self, msg: str) -> None:
        log.debug(msg)

    def warning(self, msg: str) -> None:
        log.info("yt-dlp: %s", msg)

    def error(self, msg: str) -> None:
        # Errors are raised and shown as friendly IngestErrors; logging them as well
        # printed long raw tracebacks twice during a live network outage.
        log.debug("yt-dlp: %s", msg)


JS_RUNTIMES = ("deno", "node", "bun", "qjs")


def js_runtimes() -> dict[str, dict[str, str]]:
    """Installed JavaScript runtimes, in yt-dlp's ``js_runtimes`` format.

    yt-dlp only enables deno by default. Without a runtime YouTube hides formats (on a
    live test only video-only/audio-only HLS was left), so any installed one is used.
    """
    found: dict[str, dict[str, str]] = {}
    for exe in JS_RUNTIMES:
        path = shutil.which(exe)
        if path:
            found["quickjs" if exe == "qjs" else exe] = {"path": path}
    return found


def base_options(settings: Settings) -> dict[str, Any]:
    """yt-dlp options shared by every call (all values picklable)."""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "noplaylist": True,
        "retries": 10,
        "fragment_retries": 10,
        "socket_timeout": 30,
        "concurrent_fragment_downloads": 4,
        # Prefer H.264: cheap to decode everywhere (AV1/HEVC broke decoders in
        # other clippers and decode slowly in software).
        "format_sort": ["vcodec:h264", "acodec:aac"],
    }
    runtimes = js_runtimes()
    if runtimes:
        opts["js_runtimes"] = runtimes
    if settings.ingest.cookies_file:
        opts["cookiefile"] = str(settings.ingest.cookies_file)
    elif settings.ingest.cookies_from_browser:
        opts["cookiesfrombrowser"] = (settings.ingest.cookies_from_browser,)
    if settings.ingest.proxy:
        # Downloads only: LLM and transcription calls don't go through the proxy.
        opts["proxy"] = settings.ingest.proxy
    return opts


# Seen during a real outage: DNS failing, refused and timed-out connections.
_NETWORK_MARKERS = ("failed to resolve", "nodename nor servname", "name resolution",
                    "timed out", "connection refused", "network is unreachable",
                    "connection reset", "transporterror")  # fmt: skip


def _friendly_error(exc: Exception) -> IngestError:
    text = str(exc)
    lower = text.lower()
    if "cookies database" in lower or ("cookie" in lower and "not permitted" in lower):
        return IngestError(
            "Couldn't read your browser's sign-in cookies.",
            hint="macOS only lets apps you allow read another browser's data. Start buckclips "
            "from your own Terminal (`buckclips serve`) and allow access when macOS asks, or "
            "export a cookies.txt file and set `BUCKCLIPS_INGEST__COOKIES_FILE` instead of "
            "`BUCKCLIPS_INGEST__COOKIES_FROM_BROWSER` in `.env`.",
        )
    if "sign in to confirm" in lower or "not a bot" in lower:
        # Only suggest a JS runtime when none is installed (it was suggested even with
        # Deno in use, which sent people after the wrong fix).
        sign_in = (
            "let buckclips use your browser's YouTube sign-in: add "
            "`BUCKCLIPS_INGEST__COOKIES_FROM_BROWSER=chrome` (or firefox, safari, brave) to "
            "`.env`, then try again. Still blocked? Wait a few hours or switch networks. "
            "More in `docs/troubleshooting.md`."
        )
        hint = (
            f"L{sign_in[1:]}"
            if js_runtimes()
            else f"Install Deno (`brew install deno`) and {sign_in}"
        )
        return IngestError("YouTube asked to confirm you're not a bot.", hint=hint)
    if "subscriber" in lower or "sub-only" in lower:
        return IngestError(
            "This VOD is subscriber-only.", hint="Use cookies from an account with access."
        )
    if "private" in lower:
        return IngestError("This video is private.")
    if "not available in your country" in lower or "geo" in lower:
        return IngestError("This video is region-locked.")
    if any(m in lower for m in _NETWORK_MARKERS):
        return IngestError(
            "Can't reach the platform right now (network problem).",
            hint="Check your internet connection; buckclips retries on its own while live.",
        )
    if "unsupported url" in lower:
        return IngestError(
            "This URL isn't supported by yt-dlp.", hint="Check the link or pass a local file."
        )
    return IngestError(f"Download failed: {text.splitlines()[0] if text else type(exc).__name__}")


def extract_metadata(url: str, settings: Settings) -> dict[str, Any]:
    """Fetch metadata for a single video without downloading it.

    Raises:
        IngestError: The URL is a playlist/channel, live, upcoming, still processing,
            or yt-dlp failed.
    """
    import yt_dlp

    opts = {**base_options(settings), "logger": _QuietLogger(), "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            info = ydl.sanitize_info(info)
    except yt_dlp.utils.DownloadError as exc:
        raise _friendly_error(exc) from exc
    if not isinstance(info, dict):
        raise IngestError("yt-dlp returned no metadata for this URL.")
    if info.get("_type") in _COLLECTION_TYPES:
        raise IngestError(
            "This link is a playlist or channel, not a single video.",
            hint="Paste the link of one VOD or video.",
        )
    status = info.get("live_status")
    if status in ("is_live", "is_upcoming"):
        raise IngestError(
            "This stream is live or hasn't started yet.",
            hint="To record it while it's live, use `buckclips live <url>`; or wait until "
            "the stream has ended and the VOD is available.",
        )
    if status == "post_live":
        raise IngestError(
            "The stream just ended and the platform is still processing the VOD.",
            hint="Try again later; partial VODs are missing formats and chat.",
        )
    if not info.get("duration"):
        raise IngestError("Could not determine the video's duration.")
    return info


def source_info_from_metadata(url: str, info: dict[str, Any], mode: str) -> SourceInfo:
    """Map yt-dlp metadata to our :class:`SourceInfo`."""
    duration = float(info["duration"])
    chapters = [
        Chapter(
            start=float(c.get("start_time") or 0),
            end=float(c.get("end_time") or duration),
            title=str(c.get("title") or ""),
        )
        for c in info.get("chapters") or []
        if (c.get("end_time") or duration) > (c.get("start_time") or 0)
    ]
    heatmap = [
        HeatmapPoint(
            start=float(h["start_time"]),
            end=float(h["end_time"]),
            value=min(1.0, max(0.0, float(h["value"]))),
        )
        for h in info.get("heatmap") or []
        if h.get("end_time") is not None
    ]
    subtitles = info.get("subtitles") or {}
    status = info.get("live_status")
    return SourceInfo.new(
        kind=SourceKind.URL,
        input=url,
        platform=str(info.get("extractor_key") or info.get("extractor") or "unknown"),
        video_id=str(info["id"]) if info.get("id") else None,
        title=str(info.get("title") or "untitled"),
        uploader=info.get("uploader") or info.get("channel"),
        language=info.get("language") if isinstance(info.get("language"), str) else None,
        duration=duration,
        live_status=LiveStatus(str(status)) if status in LiveStatus._value2member_map_ else None,
        chapters=chapters,
        heatmap=heatmap,
        thumbnail_url=info.get("thumbnail"),
        has_live_chat="live_chat" in subtitles,
        download_mode=mode,
    )


def video_format(max_height: int) -> str:
    """Best video ≤ ``max_height`` + best audio, preferring H.264, with fallbacks."""
    h = max_height
    return f"bv*[height<={h}][vcodec^=avc1]+ba/bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"


def proxy_format(proxy_height: int) -> str:
    """Video-only stream for analysis: the best ≤ proxy height, else the smallest."""
    h = proxy_height
    return f"bv*[height<={h}][vcodec^=avc1]/bv*[height<={h}]/wv*/w"


AUDIO_FORMAT = "ba[acodec^=mp4a]/ba/b"


def _download_worker(
    url: str, opts: dict[str, Any], ranges: list[tuple[float, float]] | None, out: Any
) -> None:
    """Child-process entry point. Sends progress/result/error dicts on ``out``."""
    import yt_dlp
    from yt_dlp.utils import download_range_func

    def hook(d: dict[str, Any]) -> None:
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            out.put({"type": "progress", "fraction": (done / total) if total else None})

    full_opts = {**opts, "logger": _QuietLogger(), "progress_hooks": [hook]}
    if ranges:
        full_opts["download_ranges"] = download_range_func(None, ranges)
    try:
        with yt_dlp.YoutubeDL(full_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            files = [
                d["filepath"] for d in info.get("requested_downloads") or [] if d.get("filepath")
            ]
        out.put({"type": "result", "files": files})
    except Exception as exc:  # report anything; the parent turns it into IngestError
        out.put({"type": "error", "message": str(exc) or type(exc).__name__})


def download(
    url: str,
    settings: Settings,
    *,
    format_spec: str,
    out_template: Path,
    ranges: Sequence[tuple[float, float]] | None = None,
    merge_format: str | None = "mp4/mkv",
    progress: ProgressFn | None = None,
    label: str = "downloading",
) -> list[Path]:
    """Download ``url`` in a child process and return the produced file paths.

    Args:
        url: Video URL.
        settings: Effective settings (cookies, retries).
        format_spec: yt-dlp format selector.
        out_template: Output path template, e.g. ``media/source.%(ext)s``.
        ranges: Optional ``(start, end)`` seconds to fetch instead of the whole video.
            yt-dlp cuts these on keyframes, so callers pad and trim precisely later.
        merge_format: Container for merged video+audio.
        progress: Callback ``(fraction | None, message)``.
        label: Message shown with progress updates.

    Raises:
        IngestError: The download failed.
        KeyboardInterrupt: Re-raised after the child process has been terminated.
    """
    opts = {
        **base_options(settings),
        "format": format_spec,
        "outtmpl": {"default": str(out_template)},
    }
    if merge_format:
        opts["merge_output_format"] = merge_format
    ranges_list = list(ranges) if ranges else None
    produced: list[str] = []
    for attempt, wait_s in enumerate((*RETRY_WAITS_S, None)):
        produced, error = _download_once(url, opts, ranges_list, progress, label)
        if error is None:
            break
        if wait_s is None or not is_transient(error):
            raise _friendly_error(RuntimeError(error))
        # YouTube refuses a request now and then (HTTP 403 on a signed link that was
        # fine a moment ago); a fresh process asks for new links.
        log.warning("download failed (%s); retrying in %gs", error.splitlines()[0], wait_s)
        if progress:
            progress(None, f"{label}: the platform refused; retry {attempt + 1} of "
                           f"{len(RETRY_WAITS_S)} in {wait_s:g}s")  # fmt: skip
        time.sleep(wait_s)
    files = [Path(f) for f in produced if Path(f).exists()]
    if not files:
        raise IngestError("yt-dlp reported success but produced no file.")
    return files


#: Waits before each retry of a download the platform refused.
RETRY_WAITS_S: tuple[float, ...] = (5.0, 15.0)
_TRANSIENT_MARKERS = (
    "http error 403",
    "http error 429",
    "http error 5",
    "unable to download video data",
    "ffmpeg exited with code",
    "timed out",
    "connection reset",
    "incomplete read",
)


def is_transient(message: str) -> bool:
    """True for a download error that often goes away when asked again."""
    lower = message.lower()
    if "not a bot" in lower or "sign in" in lower or "private" in lower:
        return False
    return any(m in lower for m in _TRANSIENT_MARKERS)


def _download_once(
    url: str,
    opts: dict[str, Any],
    ranges: list[tuple[float, float]] | None,
    progress: ProgressFn | None,
    label: str,
) -> tuple[list[str], str | None]:
    """One download in a child process: ``(files produced, error message or None)``."""
    ctx = mp.get_context("spawn")  # fork is unsafe with threads (and with macOS frameworks)
    channel = ctx.Queue()
    proc = ctx.Process(
        target=_download_worker,
        args=(url, opts, ranges, channel),
        daemon=True,
    )
    proc.start()
    result: list[str] | None = None
    error: str | None = None
    try:
        while result is None and error is None:
            try:
                msg = channel.get(timeout=0.5)
            except queue.Empty:
                if not proc.is_alive():
                    # drain anything sent just before exit
                    try:
                        msg = channel.get(timeout=1)
                    except queue.Empty:
                        error = f"download process exited unexpectedly (code {proc.exitcode})"
                        break
                else:
                    continue
            if msg["type"] == "progress" and progress:
                progress(msg["fraction"], label)
            elif msg["type"] == "result":
                result = msg["files"]
            elif msg["type"] == "error":
                error = msg["message"]
    except BaseException:
        proc.terminate()
        proc.join(5)
        if proc.is_alive():
            proc.kill()
        raise
    proc.join(10)
    return result or [], error


def download_live_chat(url: str, settings: Settings, out_template: Path) -> Path | None:
    """Download YouTube chat replay (``live_chat`` subtitle track) without the video.

    Returns:
        Path of the ``.live_chat.json`` file, or None if none was produced.
    """
    import yt_dlp

    opts = {
        **base_options(settings),
        "logger": _QuietLogger(),
        "skip_download": True,
        "writesubtitles": True,
        "subtitleslangs": ["live_chat"],
        "outtmpl": {"default": str(out_template)},
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as exc:
        log.warning("chat download failed: %s", exc)
        return None
    subs = (info or {}).get("requested_subtitles") or {}
    path = (subs.get("live_chat") or {}).get("filepath")
    return Path(path) if path and Path(path).exists() else None
