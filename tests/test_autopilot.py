"""Autopilot: channel links, what counts as new, checks and the server routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from buckclips.autopilot import (
    LIVE_EVERY_MIN,
    MAX_NEW_PER_CHECK,
    Listing,
    LiveNow,
    Video,
    Watch,
    WatchStore,
    check,
    check_live,
    feed_urls,
    live_url,
    new_videos,
)
from buckclips.config import Settings, load_settings
from buckclips.ingest.errors import IngestError
from buckclips_server import create_app

BASE = "http://127.0.0.1"


def _videos(*ids: str, status: str | None = None) -> list[Video]:
    return [
        Video(
            id=i, url=f"https://www.youtube.com/watch?v={i}", title=f"Video {i}", live_status=status
        )
        for i in ids
    ]


def _watch(**kw: Any) -> Watch:
    return Watch(
        id="w1", url="https://www.youtube.com/@demo", created_at="2026-12-16T00:00:00+00:00", **kw
    )


# --- links ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "feeds"),
    [
        (
            "https://www.youtube.com/@Demo",
            ["https://www.youtube.com/@Demo/videos", "https://www.youtube.com/@Demo/streams"],
        ),
        (
            "https://youtube.com/@Demo/featured",
            ["https://www.youtube.com/@Demo/featured"],
        ),
        ("https://www.youtube.com/@Demo/streams/", ["https://www.youtube.com/@Demo/streams"]),
        (
            "https://www.youtube.com/channel/UC123",
            [
                "https://www.youtube.com/channel/UC123/videos",
                "https://www.youtube.com/channel/UC123/streams",
            ],
        ),
        (
            "https://www.youtube.com/playlist?list=PL1",
            ["https://www.youtube.com/playlist?list=PL1"],
        ),
        (
            "https://www.youtube.com/watch?v=abc&list=PL1",
            ["https://www.youtube.com/playlist?list=PL1"],
        ),
        (
            "https://www.twitch.tv/somestreamer",
            ["https://www.twitch.tv/somestreamer/videos?filter=archives&sort=time"],
        ),
        ("https://kick.com/someone/videos", ["https://kick.com/someone/videos"]),
    ],
)
def test_feed_urls(url: str, feeds: list[str]) -> None:
    assert feed_urls(url) == feeds


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://www.youtube.com/shorts/abc",
        "https://www.twitch.tv/videos/123",
        "ftp://example.com/x",
        "not a link",
    ],
)
def test_feed_urls_refuses_single_videos(url: str) -> None:
    with pytest.raises(IngestError):
        feed_urls(url)


# --- what's new ---------------------------------------------------------------------------


def test_first_check_remembers_everything_and_clips_nothing() -> None:
    clip, remember = new_videos(_watch(), Listing("Demo", _videos("a", "b", "c")))
    assert clip == []
    assert remember == ["a", "b", "c"]


def test_first_check_backfill_clips_newest() -> None:
    clip, _ = new_videos(_watch(backfill=1), Listing("Demo", _videos("a", "b")))
    assert [v.id for v in clip] == ["a"]


def test_later_checks_clip_unseen_finished_videos() -> None:
    watch = _watch(primed=True, seen=["b", "c"])
    listing = Listing("Demo", _videos("a", "b", "c") + _videos("live1", status="is_live"))
    clip, remember = new_videos(watch, listing)
    assert [v.id for v in clip] == ["a"]
    assert remember == ["a"]  # the live one is picked up once it has finished


def test_a_burst_of_uploads_is_capped() -> None:
    ids = [f"v{i}" for i in range(10)]
    clip, remember = new_videos(_watch(primed=True), Listing("Demo", _videos(*ids)))
    assert len(clip) == MAX_NEW_PER_CHECK
    assert remember == ids


def test_due() -> None:
    from datetime import datetime, timedelta

    watch = _watch(every_min=30, last_checked_at="2026-12-16T10:00:00+00:00")
    t = datetime.fromisoformat("2026-12-16T10:00:00+00:00")
    assert not watch.due(t + timedelta(minutes=29))
    assert watch.due(t + timedelta(minutes=30))
    watch.enabled = False
    assert not watch.due(t + timedelta(hours=5))


# --- checks -----------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings()


def test_check_queues_new_videos_and_records_them(tmp_path: Path, settings: Settings) -> None:
    store = WatchStore(tmp_path / "autopilot.json")
    store.add(_watch())
    listings = iter([Listing("Demo", _videos("a")), Listing("Demo", _videos("b", "a"))])
    queued: list[str] = []

    def queue(_w: Watch, v: Video) -> tuple[str | None, str | None]:
        queued.append(v.id)
        return f"project-{v.id}", f"job-{v.id}"

    def lister(_url: str, _s: Settings) -> Listing:
        return next(listings)

    first = check(store, "local", "w1", settings, queue, lister)
    assert first is not None and first.primed and first.name == "Demo" and queued == []
    second = check(store, "local", "w1", settings, queue, lister)
    assert second is not None
    assert queued == ["b"]
    assert [c.project for c in second.history] == ["project-b"]
    assert set(second.seen) == {"a", "b"}
    assert store.get("local", "w1") == second  # saved


def test_a_video_that_fails_to_queue_is_retried(tmp_path: Path, settings: Settings) -> None:
    store = WatchStore(tmp_path / "autopilot.json")
    store.add(_watch(primed=True))
    calls: list[str] = []

    def queue(_w: Watch, v: Video) -> tuple[str | None, str | None]:
        calls.append(v.id)
        if len(calls) == 1:
            raise RuntimeError("busy")
        return "p", "j"

    def lister(_url: str, _s: Settings) -> Listing:
        return Listing("Demo", _videos("a"))

    w = check(store, "local", "w1", settings, queue, lister)
    assert w is not None and w.last_error and "busy" in w.last_error and "a" not in w.seen
    w = check(store, "local", "w1", settings, queue, lister)
    assert w is not None and w.last_error is None and "a" in w.seen
    assert calls == ["a", "a"]


def test_a_listing_error_is_kept_with_its_hint(tmp_path: Path, settings: Settings) -> None:
    store = WatchStore(tmp_path / "autopilot.json")
    store.add(_watch())

    def lister(_url: str, _s: Settings) -> Listing:
        raise IngestError("YouTube asked to confirm you're not a bot.", hint="Install Deno")

    w = check(store, "local", "w1", settings, lambda _w, _v: (None, None), lister)
    assert w is not None
    assert w.last_error == "YouTube asked to confirm you're not a bot."
    assert w.last_hint == "Install Deno"
    assert not w.primed and w.last_checked_at is not None


# --- server -----------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "projects"
    root.mkdir()
    app = create_app(workspace_root=root, ui_dir=None, start_jobs=False)
    pilot = app.state.buckclips.autopilot
    assert pilot is not None
    feed: dict[str, list[Video]] = {"videos": _videos("old1", "old2")}
    pilot._list = lambda _url, _s: Listing("Demo Channel", feed["videos"])
    c = TestClient(app, base_url=BASE)
    c.feed = feed  # type: ignore[attr-defined]
    return c


def test_server_watch_lifecycle(client: TestClient) -> None:
    assert client.get("/api/v1/health").json()["features"]["autopilot"] is True
    r = client.post(
        "/api/v1/autopilot",
        json={"url": "https://www.youtube.com/@demo", "options": {"caption_style": "pop"}},
    )
    assert r.status_code == 201, r.text
    watch = r.json()
    assert watch["name"] == "Demo Channel" and watch["primed"] and watch["history"] == []
    assert "seen" not in watch and "owner" not in watch

    dup = client.post("/api/v1/autopilot", json={"url": "https://youtube.com/@demo/"})
    assert dup.status_code == 409

    client.feed["videos"] = _videos("new1", "old1", "old2")  # type: ignore[attr-defined]
    r = client.post(f"/api/v1/autopilot/{watch['id']}/check")
    assert r.status_code == 200
    history = r.json()["history"]
    assert [h["video_id"] for h in history] == ["new1"]
    job = client.get(f"/api/v1/jobs/{history[0]['job']}").json()
    assert job["kind"] == "run"
    assert job["params"]["source"] == "https://www.youtube.com/watch?v=new1"
    assert job["params"]["caption_style"] == "pop"

    r = client.put(f"/api/v1/autopilot/{watch['id']}", json={"enabled": False, "every_min": 60})
    assert r.json()["enabled"] is False and r.json()["next_check_at"] is None
    assert client.get("/api/v1/autopilot").json()["watches"][0]["every_min"] == 60
    assert client.delete(f"/api/v1/autopilot/{watch['id']}").status_code == 200
    assert client.get("/api/v1/autopilot").json()["watches"] == []


def test_server_refuses_bad_watches(client: TestClient) -> None:
    single = client.post("/api/v1/autopilot", json={"url": "https://www.youtube.com/watch?v=x"})
    assert single.status_code == 422 and "single video" in single.json()["detail"]
    preset = client.post(
        "/api/v1/autopilot",
        json={"url": "https://www.youtube.com/@demo", "options": {"preset": "nope"}},
    )
    assert preset.status_code == 422
    fast = client.post(
        "/api/v1/autopilot", json={"url": "https://www.youtube.com/@demo", "every_min": 1}
    )
    assert fast.status_code == 422
    assert client.post("/api/v1/autopilot/missing/check").status_code == 404


def test_autopilot_can_be_turned_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    app = create_app(workspace_root=tmp_path, ui_dir=None, start_jobs=False, allow_autopilot=False)
    c = TestClient(app, base_url=BASE)
    assert c.get("/api/v1/health").json()["features"]["autopilot"] is False
    assert c.get("/api/v1/autopilot").status_code == 403


# --- live streams ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "page"),
    [
        ("https://www.youtube.com/@Demo", "https://www.youtube.com/@Demo/live"),
        ("https://youtube.com/@Demo/streams", "https://www.youtube.com/@Demo/live"),
        ("https://www.youtube.com/channel/UC123", "https://www.youtube.com/channel/UC123/live"),
        ("https://www.twitch.tv/somestreamer", "https://www.twitch.tv/somestreamer"),
        ("https://www.youtube.com/playlist?list=PL1", None),
        ("https://kick.com/someone/videos", None),
        ("https://www.youtube.com/watch?v=abc", None),
    ],
)
def test_live_url(url: str, page: str | None) -> None:
    assert live_url(url) == page


def _live_store(tmp_path: Path, **kw: Any) -> WatchStore:
    store = WatchStore(tmp_path / "autopilot.json")
    store.add(_watch(primed=True, live=True, **kw))
    return store


def test_going_live_starts_one_session_per_stream(tmp_path: Path, settings: Settings) -> None:
    store = _live_store(tmp_path)
    started: list[str] = []
    streams = iter([None, LiveNow("s1", "https://www.youtube.com/watch?v=s1", "Ranked grind"),
                    LiveNow("s1", "https://www.youtube.com/watch?v=s1", "Ranked grind"), None,
                    LiveNow("s2", "https://www.youtube.com/watch?v=s2", "Day two")])  # fmt: skip

    def start(_w: Watch, live: LiveNow) -> tuple[str | None, str | None]:
        started.append(live.id)
        return None, f"job-{live.id}"

    def live_fn(_url: str, _s: Settings) -> LiveNow | None:
        return next(streams)

    for _ in range(5):
        w = check_live(store, "local", "w1", settings, start, live_fn)
    assert started == ["s1", "s2"]  # not again while s1 stays live, not when offline
    assert w is not None and w.live_checked_at is not None and w.live_error is None
    assert [(h.kind, h.job) for h in w.history] == [("live", "job-s1"), ("live", "job-s2")]
    # The replay of a stream (same id on YouTube) isn't clipped again as a new video.
    clip, _ = new_videos(w, Listing("Demo", _videos("s1", "v9")))
    assert [v.id for v in clip] == ["v9"]


def test_a_stream_that_cannot_start_is_tried_again(tmp_path: Path, settings: Settings) -> None:
    store = _live_store(tmp_path)
    tries: list[str] = []

    def start(_w: Watch, live: LiveNow) -> tuple[str | None, str | None]:
        tries.append(live.id)
        if len(tries) == 1:
            raise RuntimeError("another live session is already recording")
        return None, "job"

    def live_fn(_u: str, _s: Settings) -> LiveNow | None:
        return LiveNow("s1", "https://www.twitch.tv/x", "Stream")

    w = check_live(store, "local", "w1", settings, start, live_fn)
    assert w is not None and w.live_error and "already recording" in w.live_error
    w = check_live(store, "local", "w1", settings, start, live_fn)
    assert w is not None and w.live_error is None and tries == ["s1", "s1"]


def test_live_checks_run_more_often_than_video_checks() -> None:
    from datetime import datetime, timedelta

    t = datetime.fromisoformat("2026-12-17T10:00:00+00:00")
    w = _watch(live=True, last_checked_at=t.isoformat(), live_checked_at=t.isoformat())
    later = t + timedelta(minutes=LIVE_EVERY_MIN)
    assert w.live_due(later) and not w.due(later)
    assert not _watch(live=False).live_due(later)
    assert not _watch(live=True, enabled=False).live_due(later)


def test_server_starts_a_live_session_when_a_watched_channel_goes_live(
    client: TestClient,
) -> None:
    pilot = client.app.state.buckclips.autopilot  # type: ignore[attr-defined]
    live: dict[str, LiveNow | None] = {"now": None}
    pilot._live = lambda _url, _s: live["now"]
    r = client.post(
        "/api/v1/autopilot", json={"url": "https://www.youtube.com/@demo", "live": True}
    )
    assert r.status_code == 201, r.text
    watch = r.json()
    assert watch["live"] is True and watch["live_checked_at"] and watch["history"] == []
    assert "live_seen" not in watch

    live["now"] = LiveNow("abc", "https://www.youtube.com/watch?v=abc", "Late night ranked")
    history = client.post(f"/api/v1/autopilot/{watch['id']}/check").json()["history"]
    assert [(h["kind"], h["title"]) for h in history] == [("live", "Late night ranked")]
    job = client.get(f"/api/v1/jobs/{history[0]['job']}").json()
    assert job["kind"] == "live" and job["params"]["url"] == "https://www.youtube.com/watch?v=abc"

    # One live session at a time: a second channel going live waits, with a note.
    other = client.post("/api/v1/autopilot", json={"url": "https://www.twitch.tv/x", "live": True})
    assert other.status_code == 201
    live["now"] = LiveNow("t1", "https://www.twitch.tv/x", "Chill stream")
    noted = client.post(f"/api/v1/autopilot/{other.json()['id']}/check").json()
    assert "already recording" in (noted["live_error"] or "") and noted["history"] == []

    off = client.put(f"/api/v1/autopilot/{watch['id']}", json={"live": False}).json()
    assert off["live"] is False


def test_server_refuses_live_for_links_that_cannot_go_live(client: TestClient) -> None:
    r = client.post(
        "/api/v1/autopilot",
        json={"url": "https://www.youtube.com/playlist?list=PL1", "live": True},
    )
    assert r.status_code == 422 and "YouTube and Twitch" in r.json()["detail"]


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("Some Streamer - Videos", "Some Streamer"),
        ("Some Streamer - Live", "Some Streamer"),
        ("twitchdev - Past Broadcasts sorted by date", "twitchdev"),
        ("twitchdev - Videos sorted by date", "twitchdev"),
        ("Plain Playlist", "Plain Playlist"),
    ],
)
def test_channel_names_lose_the_tab_suffix(raw: str, name: str) -> None:
    from buckclips.autopilot import _clean_title

    assert _clean_title({"title": raw}) == name
