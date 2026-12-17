"""Autopilot: watch a channel and clip every new video (ADR 0030).

A *watch* is a channel (YouTube, Twitch) or playlist link plus the clip options to
use. Every few minutes the server lists the channel's latest videos and queues a run
for each one it hasn't seen. The first check only remembers what is already there,
so adding a big channel never clips its whole back catalogue.

This module holds the parts that don't need a server: link handling, listing a
channel with yt-dlp (metadata only, newest first, a handful of entries), the
"what's new" decision and a small JSON store. The local server runs the schedule;
the hosted product can run the same checks from its own workers.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field

from buckclips.config import Settings
from buckclips.ingest.errors import IngestError

#: How many of a channel's newest entries each check looks at.
LIST_LIMIT = 12
#: Most videos one check queues; older new ones are remembered, not clipped.
MAX_NEW_PER_CHECK = 3
MIN_EVERY_MIN = 10
DEFAULT_EVERY_MIN = 30
#: How often a watch with ``live`` on asks whether the channel is live. One metadata
#: request; frequent enough that a session starts within a few minutes of going live.
LIVE_EVERY_MIN = 3
_LIVE_SEEN_CAP = 100
# yt-dlp's words for "this channel isn't streaming right now" (not an error).
_OFFLINE_MARKERS = ("not currently live", "is offline", "is not live", "not live now",
                    "will begin", "premieres in", "has ended")  # fmt: skip
_SEEN_CAP = 500
_HISTORY_CAP = 50
#: Clip options a watch may carry (the server's run request validates the values).
OPTION_KEYS = (
    "preset", "clip_length", "caption_style", "safe_zone", "llm", "max_cost", "language",
    "long_cuts", "find",
)  # fmt: skip
_SKIP_STATUS = ("is_live", "is_upcoming", "post_live")

_YT_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com")
_YT_TABS = ("videos", "streams", "shorts", "live", "featured", "playlists")


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="seconds")


# --- links ------------------------------------------------------------------------------


def feed_urls(url: str) -> list[str]:
    """The listing URLs to check for a channel link, newest videos first.

    A bare YouTube channel becomes its uploads and its past streams (streamers' VODs
    live under ``/streams``); a bare Twitch channel becomes its past broadcasts.
    Anything else (a playlist, a specific tab) is used as it is.

    Raises:
        IngestError: The link is a single video, or not an http(s) link.
    """
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise IngestError("Paste a channel link (https://…).")
    host = parts.netloc.lower()
    path = parts.path.rstrip("/")
    if host in _YT_HOSTS or host == "youtu.be":
        if host == "youtu.be" or path in ("/watch", "") or path.startswith(("/shorts/", "/live/")):
            if "list=" in parts.query and path in ("/watch", "/playlist"):
                return [f"https://www.youtube.com/playlist?{_only_list(parts.query)}"]
            raise IngestError(
                "That's a single video, not a channel.",
                hint="Paste the channel's link, like `https://www.youtube.com/@name`.",
            )
        if path == "/playlist":
            return [urlunsplit(("https", "www.youtube.com", path, parts.query, ""))]
        segments = path.split("/")
        # /@name, /channel/ID, /c/name, /user/name, optionally followed by a tab
        root_len = 2 if segments[1].startswith("@") else 3
        root = "/".join(segments[:root_len])
        tab = segments[root_len] if len(segments) > root_len else ""
        base = f"https://www.youtube.com{root}"
        if tab and tab in _YT_TABS:
            return [f"{base}/{tab}"]
        return [f"{base}/videos", f"{base}/streams"]
    if host.endswith("twitch.tv"):
        segments = [s for s in path.split("/") if s]
        if not segments or segments[0] in ("videos", "directory"):
            raise IngestError(
                "That isn't a Twitch channel.", hint="Paste `https://www.twitch.tv/<channel>`."
            )
        return [f"https://www.twitch.tv/{segments[0]}/videos?filter=archives&sort=time"]
    return [url]


def _only_list(query: str) -> str:
    match = re.search(r"(?:^|&)list=([^&]+)", query)
    return f"list={match.group(1)}" if match else query


def video_url(entry: dict[str, Any]) -> str | None:
    """A watchable link for a flat yt-dlp entry."""
    url = entry.get("webpage_url") or entry.get("url")
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return url
    vid = entry.get("id")
    if not vid:
        return None
    key = str(entry.get("ie_key") or entry.get("extractor_key") or "").lower()
    if key.startswith("youtube") or not key:
        return f"https://www.youtube.com/watch?v={vid}"
    return None


def live_url(url: str) -> str | None:
    """The page that shows a channel's current live stream, or None when the link can't
    go live (a playlist, one tab other than live, another site).

    YouTube channels answer at ``/live``; a Twitch channel's own page is its stream.
    """
    try:
        feeds = feed_urls(url)
    except IngestError:
        return None
    first = feeds[0]
    if first.startswith("https://www.youtube.com/") and "/playlist" not in first:
        base, _, tab = first.rpartition("/")
        if tab in ("videos", "streams", "live", "featured"):
            return f"{base}/live"
        return None
    if first.startswith("https://www.twitch.tv/"):
        return first.split("/videos", 1)[0]
    return None


@dataclass(frozen=True)
class LiveNow:
    """A stream a watched channel is broadcasting right now."""

    id: str
    url: str
    title: str


LiveFn = Callable[[str, Settings], "LiveNow | None"]


def live_now(url: str, settings: Settings) -> LiveNow | None:
    """The channel's current live stream, or None when it isn't live.

    Metadata only, one request. ``url`` is the channel link of a watch.

    Raises:
        IngestError: The link can't go live, the channel doesn't exist, or yt-dlp
            failed for another reason (network, bot check).
    """
    import yt_dlp

    from buckclips.ingest.ytdlp import _friendly_error, _QuietLogger, base_options

    page = live_url(url)
    if page is None:
        raise IngestError(
            "Only YouTube and Twitch channels can start live sessions.",
            hint="Turn live recording off for this watch, or watch the channel's own link.",
        )
    opts = {**base_options(settings), "logger": _QuietLogger(), "skip_download": True,
            "ignore_no_formats_error": True}  # fmt: skip
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.sanitize_info(ydl.extract_info(page, download=False, process=False))
    except yt_dlp.utils.DownloadError as exc:
        if any(m in str(exc).lower() for m in _OFFLINE_MARKERS):
            return None
        raise _friendly_error(exc) from exc
    if not isinstance(info, dict):
        return None
    # /live can redirect to the stream's own page; follow it once for its details.
    if info.get("_type") in ("url", "url_transparent") and info.get("url"):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.sanitize_info(
                    ydl.extract_info(info["url"], download=False, process=False)
                )
        except yt_dlp.utils.DownloadError as exc:
            if any(m in str(exc).lower() for m in _OFFLINE_MARKERS):
                return None
            raise _friendly_error(exc) from exc
    if not isinstance(info, dict):
        return None
    status = info.get("live_status")
    if status != "is_live" and not (status is None and info.get("is_live")):
        return None
    vid = str(info.get("id") or "")
    if not vid:
        return None
    return LiveNow(
        id=vid,
        url=str(info.get("webpage_url") or page),
        title=str(info.get("title") or info.get("fulltitle") or "Live stream"),
    )


# --- listing ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Video:
    """One entry of a channel listing."""

    id: str
    url: str
    title: str
    live_status: str | None = None

    @property
    def ready(self) -> bool:
        """Finished and clippable (not live, not a premiere that hasn't started)."""
        return self.live_status not in _SKIP_STATUS


@dataclass(frozen=True)
class Listing:
    """What a check found: the channel's name and its newest entries."""

    name: str | None
    videos: list[Video]


ListFn = Callable[[str, Settings], Listing]


def list_channel(url: str, settings: Settings, limit: int = LIST_LIMIT) -> Listing:
    """List a channel's newest videos with yt-dlp, without downloading anything.

    Raises:
        IngestError: The link is a single video, unsupported, or yt-dlp failed.
    """
    import yt_dlp

    from buckclips.ingest.ytdlp import _friendly_error, _QuietLogger, base_options

    opts = {
        **base_options(settings),
        "logger": _QuietLogger(),
        "skip_download": True,
        "noplaylist": False,
        "extract_flat": "in_playlist",
        "playlistend": limit,
    }
    name: str | None = None
    videos: list[Video] = []
    seen: set[str] = set()
    feeds = feed_urls(url)
    errors: list[IngestError] = []
    for feed in feeds:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.sanitize_info(ydl.extract_info(feed, download=False))
        except yt_dlp.utils.DownloadError as exc:
            # A channel without a /streams tab is normal; fail only if every feed fails.
            errors.append(_friendly_error(exc))
            continue
        if not isinstance(info, dict):
            continue
        if info.get("_type") not in ("playlist", "multi_video"):
            raise IngestError(
                "That's a single video, not a channel.",
                hint="Paste the channel's link, like `https://www.youtube.com/@name`.",
            )
        name = name or info.get("channel") or info.get("uploader") or _clean_title(info)
        for entry in info.get("entries") or []:
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            link = video_url(entry)
            vid = str(entry["id"])
            if link is None or vid in seen:
                continue
            seen.add(vid)
            videos.append(
                Video(
                    id=vid,
                    url=link,
                    title=str(entry.get("title") or vid),
                    live_status=entry.get("live_status"),
                )
            )
    if not videos and errors and len(errors) == len(feeds):
        raise errors[0]
    return Listing(name=name, videos=videos)


def _clean_title(info: dict[str, Any]) -> str | None:
    title = info.get("title")
    if not isinstance(title, str):
        return None
    # "Name - Videos" / "Name - Live" (YouTube), "Name - Past Broadcasts sorted by
    # date" (Twitch) → "Name"
    tab = r"Videos|Live|Streams|Shorts|Past Broadcasts|Highlights|Clips|Uploads"
    return re.sub(rf"\s+-\s+({tab})(\s+sorted by .*)?$", "", title).strip() or None


# --- watches ------------------------------------------------------------------------------


class Clipped(BaseModel):
    """A video Autopilot queued."""

    video_id: str
    title: str
    url: str
    at: str
    project: str | None = None
    job: str | None = None
    #: "video" for a finished video Autopilot clipped, "live" for a live session it started.
    kind: Literal["video", "live"] = "video"


class Watch(BaseModel):
    """A channel Autopilot checks for new videos."""

    id: str
    owner: str = "local"
    url: str
    name: str | None = None
    options: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    every_min: int = Field(DEFAULT_EVERY_MIN, ge=MIN_EVERY_MIN, le=24 * 60)
    created_at: str
    #: False until the first check has remembered what was already there.
    primed: bool = False
    #: Clip this many of the newest videos on the first check.
    backfill: int = Field(0, ge=0, le=MAX_NEW_PER_CHECK)
    last_checked_at: str | None = None
    last_error: str | None = None
    last_hint: str | None = None
    seen: list[str] = Field(default_factory=list)
    history: list[Clipped] = Field(default_factory=list)
    #: Start a live clipping session when the channel goes live (YouTube, Twitch).
    live: bool = False
    live_checked_at: str | None = None
    live_error: str | None = None
    #: Streams a live session was started for, so one stream starts one session.
    live_seen: list[str] = Field(default_factory=list)

    def live_due(self, now: datetime | None = None) -> bool:
        if not (self.enabled and self.live):
            return False
        if self.live_checked_at is None:
            return True
        last = datetime.fromisoformat(self.live_checked_at)
        return (now or _now()) - last >= timedelta(minutes=LIVE_EVERY_MIN)

    def due(self, now: datetime | None = None) -> bool:
        if not self.enabled:
            return False
        if self.last_checked_at is None:
            return True
        last = datetime.fromisoformat(self.last_checked_at)
        return (now or _now()) - last >= timedelta(minutes=self.every_min)

    def next_check_at(self) -> str | None:
        if not self.enabled:
            return None
        if self.last_checked_at is None:
            return _iso(_now())
        last = datetime.fromisoformat(self.last_checked_at)
        return _iso(last + timedelta(minutes=self.every_min))

    def public(self) -> dict[str, Any]:
        data = self.model_dump(exclude={"seen", "owner", "live_seen"})
        data["next_check_at"] = self.next_check_at()
        data["history"] = list(reversed(data["history"]))  # newest first
        return data


def new_videos(watch: Watch, listing: Listing) -> tuple[list[Video], list[str]]:
    """Which videos to clip now, and the ids to remember as seen.

    The first check (``primed`` False) remembers everything and clips only the
    ``backfill`` newest. Later checks clip unseen, finished videos, newest first, at
    most :data:`MAX_NEW_PER_CHECK`; the rest are remembered so a channel that
    uploaded twenty videos at once doesn't flood the queue. Live and upcoming
    entries are neither clipped nor remembered: they are picked up once finished.
    """
    ready = [v for v in listing.videos if v.ready]
    if not watch.primed:
        return ready[: watch.backfill], [v.id for v in ready]
    seen = set(watch.seen)
    fresh = [v for v in ready if v.id not in seen]
    return fresh[:MAX_NEW_PER_CHECK], [v.id for v in fresh]


def new_watch_id() -> str:
    return secrets.token_hex(4)


class WatchStore:
    """Watches in one JSON file, safe to use from the server's threads."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()

    def _load(self) -> list[Watch]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [Watch.model_validate(w) for w in raw.get("watches", [])]

    def _save(self, watches: Iterable[Watch]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"watches": [w.model_dump() for w in watches]}, indent=2))
        tmp.replace(self.path)

    def list(self, owner: str | None = None) -> list[Watch]:
        with self._lock:
            return [w for w in self._load() if owner is None or w.owner == owner]

    def get(self, owner: str, watch_id: str) -> Watch | None:
        return next((w for w in self.list(owner) if w.id == watch_id), None)

    def add(self, watch: Watch) -> Watch:
        with self._lock:
            watches = self._load()
            watches.append(watch)
            self._save(watches)
        return watch

    def update(self, owner: str, watch_id: str, fn: Callable[[Watch], None]) -> Watch | None:
        """Change a watch in place under the lock; returns it, or None if gone."""
        with self._lock:
            watches = self._load()
            for w in watches:
                if w.id == watch_id and w.owner == owner:
                    fn(w)
                    self._save(watches)
                    return w
        return None

    def remove(self, owner: str, watch_id: str) -> bool:
        with self._lock:
            watches = self._load()
            kept = [w for w in watches if not (w.id == watch_id and w.owner == owner)]
            if len(kept) == len(watches):
                return False
            self._save(kept)
            return True


QueueFn = Callable[[Watch, Video], tuple[str | None, str | None]]


def check(
    store: WatchStore,
    owner: str,
    watch_id: str,
    settings: Settings,
    queue: QueueFn,
    list_fn: ListFn = list_channel,
) -> Watch | None:
    """Check one watch now: list the channel, queue runs for new videos, save.

    ``queue`` starts a run for a video and returns ``(project id, job id)``; it may
    raise to skip a video, which is then retried on the next check.
    """
    watch = store.get(owner, watch_id)
    if watch is None:
        return None
    try:
        listing = list_fn(watch.url, settings)
    except IngestError as exc:
        reason, hint = exc.message, exc.hint

        def failed(w: Watch) -> None:
            w.last_checked_at = _iso(_now())
            w.last_error, w.last_hint = reason, hint

        return store.update(owner, watch_id, failed)
    except Exception as exc:  # yt-dlp can raise anything; keep the schedule alive
        message = f"Couldn't list the channel: {type(exc).__name__}"

        def crashed(w: Watch) -> None:
            w.last_checked_at = _iso(_now())
            w.last_error, w.last_hint = message, None

        return store.update(owner, watch_id, crashed)

    clip, remember = new_videos(watch, listing)
    queued: list[Clipped] = []
    skipped: set[str] = set()
    error: str | None = None
    for video in clip:
        try:
            project, job = queue(watch, video)
        except Exception as exc:  # retry this one next time
            skipped.add(video.id)
            error = f"Couldn't start “{video.title}”: {exc}"
            continue
        queued.append(
            Clipped(
                video_id=video.id,
                title=video.title,
                url=video.url,
                at=_iso(_now()),
                project=project,
                job=job,
            )
        )

    def done(w: Watch) -> None:
        w.last_checked_at = _iso(_now())
        w.last_error, w.last_hint = error, None
        w.name = w.name or listing.name
        w.primed = True
        known = set(w.seen)
        w.seen = (w.seen + [v for v in remember if v not in known and v not in skipped])[
            -_SEEN_CAP:
        ]
        w.history = (w.history + queued)[-_HISTORY_CAP:]

    return store.update(owner, watch_id, done)


LiveStartFn = Callable[[Watch, LiveNow], tuple[str | None, str | None]]


def check_live(
    store: WatchStore,
    owner: str,
    watch_id: str,
    settings: Settings,
    start: LiveStartFn,
    live_fn: LiveFn = live_now,
) -> Watch | None:
    """Ask whether a watched channel is live; start one live session per stream.

    ``start`` begins a live session and returns ``(project id, job id)``; it may raise
    (another session is already recording), and the stream is then tried again on the
    next check. The stream's id is also remembered as seen, so its replay (the same
    id on YouTube) isn't clipped a second time as a new video.
    """
    watch = store.get(owner, watch_id)
    if watch is None or not watch.live:
        return watch
    error: str | None = None
    started: Clipped | None = None
    try:
        now_live = live_fn(watch.url, settings)
    except IngestError as exc:
        now_live, error = None, exc.message
    except Exception as exc:  # yt-dlp can raise anything; keep the schedule alive
        now_live, error = None, f"Couldn't check whether the channel is live: {type(exc).__name__}"
    if now_live is not None and now_live.id not in watch.live_seen:
        try:
            project, job = start(watch, now_live)
        except Exception as exc:
            error = f"Couldn't start recording “{now_live.title}”: {exc}"
        else:
            started = Clipped(video_id=now_live.id, title=now_live.title, url=now_live.url,
                              at=_iso(_now()), project=project, job=job, kind="live")  # fmt: skip

    def done(w: Watch) -> None:
        w.live_checked_at = _iso(_now())
        w.live_error = error
        if started is not None:
            w.live_seen = [*w.live_seen, started.video_id][-_LIVE_SEEN_CAP:]
            if started.video_id not in w.seen:
                w.seen = [*w.seen, started.video_id][-_SEEN_CAP:]
            w.history = [*w.history, started][-_HISTORY_CAP:]

    return store.update(owner, watch_id, done)
