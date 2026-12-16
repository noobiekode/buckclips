from __future__ import annotations

import json
import socket
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from buckclips.live.chat import (
    CHAT_RAW,
    ChatSink,
    chat_log,
    chat_source,
    parse_twitch_line,
    parse_youtube_live_line,
    run_twitch_chat,
    twitch_channel,
)
from buckclips.models import ChatKind, LiveSession
from buckclips.pipeline import Workspace, write_model


def test_twitch_privmsg_with_tags_and_emotes() -> None:
    line = ("@badge-info=;display-name=Foo;emotes=25:0-4,12-16/1902:6-10;"
            "tmi-sent-ts=1700000000123;user-id=42 :foo!foo@foo.tmi.twitch.tv "
            "PRIVMSG #chan :Kappa Keepo Kappa")  # fmt: skip
    msg = parse_twitch_line(line)
    assert msg is not None
    assert msg["wall"] == 1700000000.123 and msg["author"] == "42"
    assert msg["text"] == "Kappa Keepo Kappa" and msg["emotes"] == ["Kappa", "Keepo"]
    assert msg["kind"] is ChatKind.MESSAGE


def test_twitch_subs_bits_and_noise() -> None:
    sub = parse_twitch_line("@msg-id=sub;tmi-sent-ts=1 :tmi.twitch.tv USERNOTICE #chan :yay")
    assert sub is None  # USERNOTICE from the server has no user prefix: not a viewer line
    resub = parse_twitch_line("@msg-id=resub;tmi-sent-ts=1 :bob!bob@x USERNOTICE #chan :yay")
    assert resub is not None and resub["kind"] is ChatKind.MEMBERSHIP
    cheer = parse_twitch_line("@bits=100;tmi-sent-ts=1 :al!al@x PRIVMSG #chan :cheer100 gg")
    assert cheer is not None and cheer["kind"] is ChatKind.PAID
    escaped = parse_twitch_line(r"@display-name=a\sb;tmi-sent-ts=1 :ab!ab@x PRIVMSG #c :hi")
    assert escaped is not None and escaped["text"] == "hi"
    assert parse_twitch_line(":tmi.twitch.tv 001 justinfan1 :Welcome, GLHF!") is None
    assert parse_twitch_line("PING :tmi.twitch.tv") is None


def test_channels_and_sources() -> None:
    assert twitch_channel("https://www.twitch.tv/GamerFleet") == "gamerfleet"
    assert twitch_channel("https://www.twitch.tv/videos/123") is None
    assert twitch_channel("https://www.youtube.com/watch?v=x") is None
    assert chat_source("https://www.twitch.tv/x", "") == "twitch"
    assert chat_source("https://www.youtube.com/watch?v=x", "Youtube") == "youtube"
    assert chat_source("https://kick.com/x", "Kick") is None


def test_twitch_reader_against_a_local_server(tmp_path: Path) -> None:
    """Login handshake, PING/PONG, messages, clean stop: against a fake chat server."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    received: list[str] = []

    def serve() -> None:
        conn, _ = server.accept()
        conn.settimeout(5)
        buf = b""
        while b"JOIN #chan" not in buf:
            buf += conn.recv(4096)
        received.extend(buf.decode().split("\r\n"))
        conn.sendall(b"PING :tmi.twitch.tv\r\n")
        pong = conn.recv(4096).decode()
        received.append(pong.strip())
        conn.sendall(
            b"@tmi-sent-ts=1700000000000;user-id=1 :a!a@x PRIVMSG #chan :KEKW\r\n"
            b"@tmi-sent-ts=1700000001000;user-id=2 :b!b@x PRIVMSG #chan :gg\r\n"
        )
        threading.Event().wait(1.5)
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    sink = ChatSink(tmp_path / "chat_raw.jsonl")
    stop = threading.Event()
    warnings: list[str] = []
    reader = threading.Thread(target=run_twitch_chat, args=("chan", sink, stop, warnings.append),
                              kwargs={"host": "127.0.0.1", "port": port, "use_tls": False},
                              daemon=True)  # fmt: skip
    reader.start()
    for _ in range(50):
        if sink.count >= 2:
            break
        threading.Event().wait(0.1)
    stop.set()
    reader.join(5)
    server.close()
    assert "PASS SCHMOOPIIE" in received and any(r.startswith("NICK justinfan") for r in received)
    assert "PONG :tmi.twitch.tv" in received
    rows = [json.loads(line) for line in sink.path.read_text().splitlines()]
    assert [r["text"] for r in rows] == ["KEKW", "gg"] and rows[0]["wall"] == 1700000000.0
    assert rows[0]["author"] != "1"  # authors are pseudonymised
    assert not reader.is_alive()


def test_youtube_live_line() -> None:
    emoji = {"emoji": {"emojiId": "x", "isCustomEmoji": True, "shortcuts": [":yt:"]}}
    renderer = {
        "message": {"runs": [{"text": "bhai "}, emoji]},
        "authorExternalChannelId": "UC123",
        "timestampUsec": "1700000000500000",
    }
    item = {"liveChatTextMessageRenderer": renderer}
    row = {"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": item}}]},
           "videoOffsetTimeMsec": "0", "isLive": True}  # fmt: skip
    (msg,) = parse_youtube_live_line(row)
    assert msg["wall"] == 1700000000.5 and msg["text"] == "bhai :yt:" and msg["emotes"] == ["yt"]


def test_chat_log_places_messages_on_the_stream_timeline(tmp_path: Path) -> None:
    ws = Workspace.open_or_create(tmp_path / "p")
    write_model(ws.path("live/session.json"), LiveSession.new(
        source="u", mode="url", status="recording", started_at=datetime.now(UTC),
        wall_start=1000.0))  # fmt: skip
    sink = ChatSink(ws.path(CHAT_RAW))
    for wall, text in ((995.0, "before the recording"), (1030.0, "b"), (1010.5, "a"),
                       (1100.0, "late")):  # fmt: skip
        sink.add(wall, "viewer", text, [])
    log = chat_log(ws)
    assert [(m.t, m.text) for m in log.messages] == [(10.5, "a"), (30.0, "b"), (100.0, "late")]
    assert [m.text for m in chat_log(ws, start=20, end=60).messages] == ["b"]
    assert log.available and log.source == "live"


def test_a_silent_chat_connection_is_detected_and_redialled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the internet dropped, the reader sat on a dead socket forever (real run)."""
    import buckclips.live.chat as chat_mod

    monkeypatch.setattr(chat_mod, "_SILENCE_S", 2.5)  # > the 1 s read timeout, as live
    monkeypatch.setattr(chat_mod, "_PING_EVERY_S", 0.3)
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(2)
    port = server.getsockname()[1]
    accepted: list[socket.socket] = []

    def serve() -> None:
        for _ in range(2):  # accept, then stay silent: a dead link looks like this
            conn, _ = server.accept()
            accepted.append(conn)

    threading.Thread(target=serve, daemon=True).start()
    sink = ChatSink(tmp_path / "c.jsonl")
    stop = threading.Event()
    warnings: list[str] = []
    reader = threading.Thread(target=run_twitch_chat, args=("chan", sink, stop, warnings.append),
                              kwargs={"host": "127.0.0.1", "port": port, "use_tls": False},
                              daemon=True)  # fmt: skip
    reader.start()
    for _ in range(100):
        if len(accepted) >= 2:
            break
        threading.Event().wait(0.1)
    stop.set()
    reader.join(5)
    server.close()
    assert len(accepted) == 2  # it gave up on the silent connection and dialled again
    assert any("no data from chat" in w for w in warnings)
    first = accepted[0].recv(65536).decode(errors="replace")
    assert "PING :buckclips" in first  # it probed the connection before giving up
