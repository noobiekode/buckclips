"""yt-dlp integration logic with yt-dlp itself stubbed out (no network)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest

from buckclips.config import Settings, load_settings
from buckclips.ingest import ytdlp
from buckclips.ingest.errors import IngestError
from buckclips.models import LiveStatus

SAMPLE_INFO: dict[str, Any] = {
    "id": "v123",
    "title": "Ranked grind",
    "uploader": "streamer",
    "duration": 7200,
    "extractor_key": "TwitchVod",
    "live_status": "was_live",
    "chapters": [
        {"start_time": 0, "end_time": 1800, "title": "Just Chatting"},
        {"start_time": 1800, "end_time": 7200, "title": "Valorant"},
    ],
    "heatmap": [{"start_time": 0, "end_time": 72, "value": 0.3}],
    "subtitles": {"live_chat": [{"ext": "json"}]},
}


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)


class _FakeYDL:
    info: ClassVar[dict[str, Any]] = {}
    error: ClassVar[Exception | None] = None

    def __init__(self, opts: dict[str, Any]) -> None:
        self.opts = opts

    def __enter__(self) -> _FakeYDL:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
        if self.error:
            raise self.error
        return self.info

    def sanitize_info(self, info: dict[str, Any]) -> dict[str, Any]:
        return info


@pytest.fixture
def fake_ydl(monkeypatch: pytest.MonkeyPatch) -> type[_FakeYDL]:
    import yt_dlp

    class Fake(_FakeYDL):
        pass

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Fake)
    return Fake


def test_metadata_maps_to_source_info(settings: Settings, fake_ydl: type[_FakeYDL]) -> None:
    fake_ydl.info = SAMPLE_INFO
    meta = ytdlp.extract_metadata("https://www.twitch.tv/videos/123", settings)
    src = ytdlp.source_info_from_metadata("https://www.twitch.tv/videos/123", meta, "staged")
    assert src.platform == "TwitchVod"
    assert src.duration == 7200
    assert src.live_status is LiveStatus.WAS_LIVE
    assert [c.title for c in src.chapters] == ["Just Chatting", "Valorant"]
    assert src.heatmap[0].value == 0.3
    assert src.has_live_chat


@pytest.mark.parametrize(
    ("patch", "needle"),
    [
        ({"_type": "playlist"}, "playlist"),
        ({"live_status": "is_live"}, "live"),
        ({"live_status": "post_live"}, "processing"),
        ({"duration": None}, "duration"),
    ],
)
def test_metadata_rejections(
    settings: Settings, fake_ydl: type[_FakeYDL], patch: dict[str, Any], needle: str
) -> None:
    fake_ydl.info = {**SAMPLE_INFO, **patch}
    with pytest.raises(IngestError, match=needle):
        ytdlp.extract_metadata("https://example.com/v", settings)


def test_bot_check_gets_cookie_hint(settings: Settings, fake_ydl: type[_FakeYDL]) -> None:
    import yt_dlp

    fake_ydl.error = yt_dlp.utils.DownloadError("Sign in to confirm you're not a bot")
    with pytest.raises(IngestError) as info:
        ytdlp.extract_metadata("https://youtube.com/watch?v=x", settings)
    assert info.value.hint and "COOKIES_FROM_BROWSER" in info.value.hint


def test_cookie_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    s = load_settings(
        user_config=tmp_path / "x",
        environ={"BUCKCLIPS_INGEST__COOKIES_FROM_BROWSER": "firefox"},
        load_dotenv_file=False,
    )
    assert ytdlp.base_options(s)["cookiesfrombrowser"] == ("firefox",)


def test_format_strings_cap_height() -> None:
    assert "height<=720" in ytdlp.video_format(720)
    assert ytdlp.proxy_format(480).endswith("/wv*/w")


def test_child_process_download_over_http(settings: Settings, tmp_path: Path) -> None:
    """Exercise the real spawn/queue download path against a local HTTP server."""
    import functools
    import http.server
    import shutil
    import threading

    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    from buckclips.media import find_tools
    from buckclips.testing.synth import SynthSpec, make_stream

    serve_dir = tmp_path / "www"
    make_stream(
        find_tools(),
        serve_dir / "clip.mp4",
        SynthSpec(duration=3, bursts=(), width=320, height=180),
    )
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(serve_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/clip.mp4"
        seen: list[float | None] = []
        files = ytdlp.download(
            url,
            settings,
            format_spec="b",
            out_template=tmp_path / "out" / "source.%(ext)s",
            merge_format=None,
            progress=lambda f, m: seen.append(f),
        )
    finally:
        server.shutdown()
    assert files[0].exists() and files[0].stat().st_size > 1000


def test_installed_js_runtimes_are_passed_to_ytdlp(monkeypatch: pytest.MonkeyPatch) -> None:
    """yt-dlp enables only deno by default; with just node installed YouTube hid formats."""
    import buckclips.ingest.ytdlp as ytdlp_mod

    monkeypatch.setattr("buckclips.ingest.ytdlp.shutil.which",
                        lambda exe: "/usr/bin/node" if exe == "node" else None)  # fmt: skip
    assert ytdlp_mod.js_runtimes() == {"node": {"path": "/usr/bin/node"}}
    from buckclips.config import load_settings

    opts = ytdlp_mod.base_options(load_settings(environ={}, load_dotenv_file=False))
    assert opts["js_runtimes"] == {"node": {"path": "/usr/bin/node"}}
    monkeypatch.setattr("buckclips.ingest.ytdlp.shutil.which", lambda exe: None)
    assert "js_runtimes" not in ytdlp_mod.base_options(
        load_settings(environ={}, load_dotenv_file=False))  # fmt: skip


def test_network_failures_get_a_plain_message() -> None:
    """A real outage printed raw TransportError tracebacks; now it says what's wrong."""
    from buckclips.ingest.ytdlp import _friendly_error

    raw = ("ERROR: [twitch:stream] x: Unable to download JSON metadata: HTTPSConnection("
           "host='gql.twitch.tv', port=443): Failed to resolve 'gql.twitch.tv' ([Errno 8] "
           "nodename nor servname provided, or not known)")  # fmt: skip
    err = _friendly_error(RuntimeError(raw))
    assert "network problem" in err.message and "internet" in (err.hint or "")


def test_unreadable_browser_cookies_explain_the_macos_lock() -> None:
    """Seen on macOS when the server ran from an app not allowed to read Chrome's data."""
    from buckclips.ingest.ytdlp import _friendly_error

    raw = ("ERROR: could not find chrome cookies database in "
           '"/Users/someone/Library/Application Support/Google/Chrome"')  # fmt: skip
    err = _friendly_error(RuntimeError(raw))
    assert "cookies" in err.message and "COOKIES_FILE" in (err.hint or "")


def test_proxy_is_used_for_downloads_only_and_kept_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from buckclips.config import load_settings
    from buckclips.ingest.ytdlp import base_options
    from buckclips.redact import redact

    url = "http://user:hunter2-secret@proxy.example:8080"
    env = {"BUCKCLIPS_INGEST__PROXY": url}
    settings = load_settings(environ=env, load_dotenv_file=False)
    assert base_options(settings)["proxy"] == url
    monkeypatch.setenv("BUCKCLIPS_INGEST__PROXY", url)
    assert "hunter2" not in redact(f"failed via {url}")


def test_the_bot_check_hint_only_suggests_deno_when_no_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from buckclips.ingest import ytdlp

    err = RuntimeError("ERROR: Sign in to confirm you're not a bot")
    monkeypatch.setattr(ytdlp, "js_runtimes", lambda: {"deno": {"path": "/x/deno"}})
    with_runtime = ytdlp._friendly_error(err).hint or ""
    assert "Deno" not in with_runtime and with_runtime.startswith("Let buckclips use")
    monkeypatch.setattr(ytdlp, "js_runtimes", lambda: {})
    assert (ytdlp._friendly_error(err).hint or "").startswith("Install Deno")


def test_a_refused_download_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """YouTube refused two downloads (HTTP 403) in the Docker test; a fresh ask worked."""
    out = tmp_path / "a.m4a"
    out.write_bytes(b"x")
    replies = iter([
        ([], "ERROR: unable to download video data: HTTP Error 403: Forbidden"),
        ([], "ERROR: ffmpeg exited with code 8"),
        ([str(out)], None),
    ])  # fmt: skip
    monkeypatch.setattr(ytdlp, "_download_once", lambda *a, **k: next(replies))
    monkeypatch.setattr("buckclips.ingest.ytdlp.time.sleep", lambda s: None)
    settings = load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)
    files = ytdlp.download("https://x.y/v", settings, format_spec="ba",
                           out_template=tmp_path / "a.%(ext)s")  # fmt: skip
    assert files == [out]


def test_a_lasting_refusal_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def once(*a: object, **k: object) -> tuple[list[str], str | None]:
        calls.append(1)
        return [], "ERROR: [youtube] Sign in to confirm you're not a bot"

    monkeypatch.setattr(ytdlp, "_download_once", once)
    monkeypatch.setattr("buckclips.ingest.ytdlp.time.sleep", lambda s: None)
    settings = load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)
    with pytest.raises(IngestError, match="not a bot"):
        ytdlp.download("https://x.y/v", settings, format_spec="ba",
                       out_template=tmp_path / "a.%(ext)s")  # fmt: skip
    assert len(calls) == 1


def test_retries_stop_after_the_last_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def once(*a: object, **k: object) -> tuple[list[str], str | None]:
        calls.append(1)
        return [], "ERROR: HTTP Error 403: Forbidden"

    monkeypatch.setattr(ytdlp, "_download_once", once)
    monkeypatch.setattr("buckclips.ingest.ytdlp.time.sleep", lambda s: None)
    settings = load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)
    with pytest.raises(IngestError):
        ytdlp.download("https://x.y/v", settings, format_spec="ba",
                       out_template=tmp_path / "a.%(ext)s")  # fmt: skip
    assert len(calls) == len(ytdlp.RETRY_WAITS_S) + 1
