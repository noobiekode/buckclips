from __future__ import annotations

import itertools
import json
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from buckclips.config import Settings, load_settings
from buckclips.ingest.errors import IngestError
from buckclips.live import LiveStream, Recorder, rtmp_url
from buckclips.live.recorder import AUDIO_RATE, ffmpeg_input_args
from buckclips.live.resolve import stream_from_info
from buckclips.live.session import session_id, url_label
from buckclips.media import find_tools, run_ffmpeg
from buckclips.models import LiveSession, SegmentRecord
from buckclips.pipeline import Workspace, read_model

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def test_session_names() -> None:
    assert url_label("https://www.twitch.tv/gamerfleet") == "gamerfleet"
    assert url_label("https://www.youtube.com/@Gamer_Fleet/live") == "@Gamer_Fleet"
    assert url_label("https://www.youtube.com/watch?v=abc123") == "abc123"
    assert session_id("@Gamer_Fleet", datetime(2026, 11, 24, 21, 30)) == (
        "live-gamer-fleet-20261124-2130")  # fmt: skip


def test_only_live_streams_are_accepted() -> None:
    live = stream_from_info({"live_status": "is_live", "is_live": True, "url": "https://x/m3u8",
                             "http_headers": {"User-Agent": "UA"}, "title": "T",
                             "channel": "C", "extractor_key": "Twitch"})  # fmt: skip
    assert live.media_url == "https://x/m3u8" and live.headers == {"User-Agent": "UA"}
    parts = [{"url": "https://v", "vcodec": "avc1", "acodec": "none"},
             {"url": "https://a", "vcodec": "none", "acodec": None}]  # fmt: skip
    split = stream_from_info({"live_status": "is_live", "is_live": True, "url": "https://v",
                              "requested_formats": parts})  # fmt: skip
    assert (split.media_url, split.audio_url) == ("https://v", "https://a")
    args = ffmpeg_input_args("u", "url", split)
    assert args.count("-i") == 2 and args[-1] == "https://a"
    with pytest.raises(IngestError, match="hasn't started"):
        stream_from_info({"live_status": "is_upcoming", "url": "u"})
    with pytest.raises(IngestError, match="isn't a live stream"):
        stream_from_info({"live_status": "was_live", "url": "u"})


def test_input_args() -> None:
    http = LiveStream(media_url="https://cdn/x.m3u8", headers={"User-Agent": "UA"})
    args = ffmpeg_input_args("https://twitch.tv/x", "url", http)
    assert args[:2] == ["-headers", "User-Agent: UA\r\n"] and "-rw_timeout" in args
    assert args[-2:] == ["-i", "https://cdn/x.m3u8"]
    rtmp = ffmpeg_input_args(rtmp_url(1935), "rtmp", None)
    assert rtmp == ["-listen", "1", "-i", "rtmp://127.0.0.1:1935/live/stream"]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return load_settings(
        overrides={"live": {"segment_s": 2, "reconnect_timeout_s": 30, "rtmp_port": 19352}},
        user_config=tmp_path / "x", environ={}, load_dotenv_file=False,
    )  # fmt: skip


def _clip(path: Path, seconds: float, tone: int) -> Path:
    # Keyframes every 1 s so 2 s segments can be cut where they should be.
    run_ffmpeg(find_tools(), [
        "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d={seconds}",
        "-f", "lavfi", "-i", f"sine=f={tone}:d={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(path),
    ])  # fmt: skip
    return path


def _records(ws: Workspace) -> list[SegmentRecord]:
    lines = ws.path("live/segments.jsonl").read_text().splitlines()
    return [SegmentRecord.model_validate_json(line) for line in lines]


@needs_ffmpeg
def test_reconnect_continues_one_timeline(tmp_path: Path, settings: Settings) -> None:
    """A drop, a failed re-resolve, then the stream again: one timeline with a gap."""
    a = _clip(tmp_path / "a.mp4", 6, 440)
    b = _clip(tmp_path / "b.mp4", 6, 880)
    script: list[object] = [
        LiveStream(media_url=str(a), title="Test stream", channel="me"),
        IngestError("network down"),  # transient: wait and retry
        LiveStream(media_url=str(b)),
        IngestError("This isn't a live stream (or it has ended)."),
    ]

    def resolve(url: str, s: Settings) -> LiveStream:
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, LiveStream)
        return item

    ws = Workspace.open_or_create(tmp_path / "p", source="https://twitch.tv/me")
    kinds: list[str] = []
    rec = Recorder(ws, settings, "https://twitch.tv/me", "url", find_tools(), resolve=resolve,
                   on_event=lambda k, s: kinds.append(k.split(":")[0]))  # fmt: skip
    session = rec.run(threading.Event())

    assert session.status == "ended" and session.end_reason == "the stream ended"
    assert session.runs == 2 and session.title == "Test stream"
    assert len(session.gaps) == 1 and session.gaps[0].end - session.gaps[0].start >= 1.5
    recs = _records(ws)
    assert recs[0].start == 0 and {r.run for r in recs} == {0, 1}
    for prev, nxt in itertools.pairwise(recs):
        assert nxt.start >= prev.end - 0.05  # never goes backwards
    second = [r for r in recs if r.run == 1]
    assert second[0].start == pytest.approx(session.gaps[0].end, abs=0.05)
    # Audio sample i is at stream time i/16000, gaps included (as silence).
    pcm_seconds = ws.path("live/audio.pcm").stat().st_size / 2 / AUDIO_RATE
    assert pcm_seconds == pytest.approx(session.recorded_s, abs=0.01)
    assert session.recorded_s == pytest.approx(12 + session.gaps[0].end - session.gaps[0].start,
                                               abs=0.6)  # fmt: skip
    assert "reconnecting" in kinds and kinds[-1] == "ended"
    assert read_model(ws.path("live/session.json"), LiveSession).segments == len(recs)


@needs_ffmpeg
def test_disk_cap_deletes_the_oldest_segments(tmp_path: Path, settings: Settings) -> None:
    clip = _clip(tmp_path / "a.mp4", 8, 440)
    settings.live.max_disk_gb = 60_000 / 1024**3  # ~60 KB: two small segments at most
    ws = Workspace.open_or_create(tmp_path / "p", source="u")
    script = [LiveStream(media_url=str(clip)), IngestError("isn't a live stream")]

    def resolve(url: str, s: Settings) -> LiveStream:
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, LiveStream)
        return item

    warnings: list[str] = []

    def collect(kind: str, s: LiveSession) -> None:
        if kind.startswith("warning"):
            warnings.append(kind)

    rec = Recorder(ws, settings, "u", "url", find_tools(), resolve=resolve, on_event=collect)
    session = rec.run(threading.Event())
    recs = _records(ws)
    assert any(r.deleted for r in recs) and not recs[-1].deleted
    assert all(not ws.path(r.file).exists() for r in recs if r.deleted)
    kept = [r for r in recs if not r.deleted]
    # Under the cap, unless the newest segment alone is bigger (it is always kept).
    assert session.disk_bytes <= 60_000 or len(kept) == 1
    assert any("disk cap" in w for w in warnings)


@needs_ffmpeg
def test_obs_mode_records_a_real_time_stream(tmp_path: Path, settings: Settings) -> None:
    """OBS-style: a publisher pushes RTMP in real time to our loopback listener."""
    tools = find_tools()
    clip = _clip(tmp_path / "a.mp4", 7, 440)
    ws = Workspace.open_or_create(tmp_path / "p", source="rtmp")
    url = rtmp_url(settings.live.rtmp_port)
    rec = Recorder(ws, settings, url, "rtmp", tools)
    stop = threading.Event()
    thread = threading.Thread(target=rec.run, args=(stop,))
    thread.start()
    time.sleep(1.5)  # the listener must be up before OBS connects
    pub = subprocess.run([str(tools.ffmpeg), "-v", "quiet", "-re", "-i", str(clip), "-c", "copy",
                          "-f", "flv", url], check=False, timeout=30)  # fmt: skip
    thread.join(timeout=30)
    assert not thread.is_alive() and pub.returncode == 0
    session = read_model(ws.path("live/session.json"), LiveSession)
    assert session.mode == "rtmp" and session.end_reason == "OBS stopped streaming"
    assert session.recorded_s == pytest.approx(7, abs=0.5) and session.segments >= 3
    meta = json.loads(ws.path("live/session.json").read_text())
    assert meta["source"].startswith("rtmp://127.0.0.1:")  # never listens on the network


def test_permanent_errors_end_the_session_at_once(tmp_path: Path, settings: Settings) -> None:
    """'Requested format is not available' used to be retried for 5 minutes."""
    calls: list[int] = []

    def resolve(url: str, s: Settings) -> LiveStream:
        calls.append(1)
        raise IngestError("Download failed: Requested format is not available")

    ws = Workspace.open_or_create(tmp_path / "p", source="u")
    started = time.monotonic()
    session = Recorder(ws, settings, "u", "url", find_tools(), resolve=resolve).run(
        threading.Event()
    )
    assert session.status == "failed" and "format is not available" in (session.end_reason or "")
    assert len(calls) == 1 and time.monotonic() - started < 5


def test_offline_warnings_are_not_repeated(tmp_path: Path, settings: Settings) -> None:
    script: list[object] = [
        IngestError("Can't reach the platform right now (network problem).")
    ] * 3
    script.append(IngestError("This isn't a live stream (or it has ended)."))

    def resolve(url: str, s: Settings) -> LiveStream:
        item = script.pop(0)
        assert isinstance(item, Exception)
        raise item

    import buckclips.live.recorder as rec_mod

    warnings: list[str] = []
    ws = Workspace.open_or_create(tmp_path / "p", source="u")
    original = rec_mod._BACKOFF_S
    rec_mod._BACKOFF_S = (0.05,)  # type: ignore[assignment]  # fast retries in the test
    try:
        Recorder(ws, settings, "u", "url", find_tools(), resolve=resolve,
                 on_event=lambda k, s: warnings.append(k) if k.startswith("warning") else None,
                 ).run(threading.Event())  # fmt: skip
    finally:
        rec_mod._BACKOFF_S = original
    assert len([w for w in warnings if "network problem" in w]) == 1
