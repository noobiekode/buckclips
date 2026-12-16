"""Live chat while a stream runs (ADR 0027, L2).

Readers append to ``live/chat_raw.jsonl``, one message per line with the **wall-clock
time it was sent** (``wall``, Unix seconds), pseudonymised author, text, emote names
and kind. Wall time is the source of truth: the recorder stores the wall time of
stream time 0 (``session.wall_start``), so ``t = wall - wall_start`` places a message
on the stream timeline (:func:`chat_log`). Chat is optional: a reader that fails
records a warning and the session continues without it.

- **Twitch:** the official, documented chat over IRC (TLS, port 6697) with an
  anonymous ``justinfanNNNN`` login: read-only, no account or credentials.
- **YouTube:** yt-dlp's live-chat downloader (``live_chat`` subtitles) in a child
  process, tailing the file it appends to. It uses YouTube's undocumented chat API,
  so it can break; it's isolated here and fails gracefully (ADR 0027 L-D6).
"""

from __future__ import annotations

import json
import multiprocessing as mp
import random
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from buckclips.config import Settings
from buckclips.ingest.chat.parsers import _YT_RENDERERS, _yt_text, author_id
from buckclips.models import ChatKind, ChatLog, ChatMessage, LiveSession
from buckclips.pipeline import Workspace, read_model

CHAT_RAW = "live/chat_raw.jsonl"
TWITCH_HOST, TWITCH_PORT = "irc.chat.twitch.tv", 6697
_PING_EVERY_S = 60.0
_SILENCE_S = 90.0

WarnFn = Callable[[str], None]


class ChatSink:
    """Thread-safe appender for ``chat_raw.jsonl`` with a running count."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.count = 0
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, wall: float, author: str, text: str, emotes: list[str],
            kind: ChatKind = ChatKind.MESSAGE) -> None:  # fmt: skip
        row = {"wall": round(wall, 3), "author": author_id(author), "text": text,
               "emotes": emotes, "kind": kind.value}  # fmt: skip
        line = json.dumps(row, ensure_ascii=False) + "\n"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line)
            self.count += 1


# --- Twitch -------------------------------------------------------------------------------

_TAG_ESCAPES = {r"\s": " ", r"\:": ";", r"\\": "\\", r"\r": "\r", r"\n": "\n"}


def _unescape_tag(value: str) -> str:
    return re.sub(r"\\[s:\\rn]", lambda m: _TAG_ESCAPES[m.group(0)], value)


def parse_twitch_line(line: str) -> dict[str, Any] | None:
    """Parse one IRC line into a message dict, or None if it isn't a chat message.

    With the ``twitch.tv/tags`` capability a message looks like::

        @display-name=Foo;emotes=25:0-4;tmi-sent-ts=1700000000000 :foo!foo@foo.tmi.twitch.tv
        PRIVMSG #chan :Kappa hi
    """
    tags: dict[str, str] = {}
    rest = line
    if rest.startswith("@"):
        raw_tags, _, rest = rest[1:].partition(" ")
        for part in raw_tags.split(";"):
            key, _, value = part.partition("=")
            tags[key] = _unescape_tag(value)
    match = re.match(r":(\S+?)!\S+ (PRIVMSG|USERNOTICE) #\S+(?: :(.*))?$", rest)
    if not match:
        return None
    login, command, text = match.group(1), match.group(2), match.group(3) or ""
    emotes: list[str] = []
    # emotes=25:0-4,12-16/1902:6-10 -> the emote names are those character ranges.
    for spec in filter(None, tags.get("emotes", "").split("/")):
        _, _, ranges = spec.partition(":")
        first = ranges.split(",")[0]
        if "-" in first:
            a, b = (int(x) for x in first.split("-"))
            name = text[a : b + 1]
            if name and name not in emotes:
                emotes.append(name)
    sent_ms = tags.get("tmi-sent-ts")
    kind = ChatKind.MESSAGE
    if command == "USERNOTICE":
        kind = ChatKind.MEMBERSHIP  # subs, resubs, gifted subs, raids
    elif tags.get("bits"):
        kind = ChatKind.PAID
    return {
        "wall": int(sent_ms) / 1000 if sent_ms and sent_ms.isdigit() else time.time(),
        "author": tags.get("user-id") or login,
        "text": text,
        "emotes": emotes,
        "kind": kind,
    }


def twitch_channel(url: str) -> str | None:
    """``https://www.twitch.tv/<channel>`` -> ``channel`` (lowercase), else None."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if "twitch.tv" not in parsed.netloc:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if not parts or parts[0] in ("videos", "directory", "settings"):
        return None
    return parts[0].lower()


def run_twitch_chat(channel: str, sink: ChatSink, stop: threading.Event, warn: WarnFn,
                    *, host: str = TWITCH_HOST, port: int = TWITCH_PORT,
                    use_tls: bool = True) -> None:  # fmt: skip
    """Read a Twitch channel's chat until ``stop``; reconnects with backoff."""
    backoff = 1.0
    while not stop.is_set():
        try:
            raw = socket.create_connection((host, port), timeout=10)
            sock: socket.socket = raw
            if use_tls:
                sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            sock.settimeout(1.0)
            nick = f"justinfan{random.randint(10000, 99999)}"
            for cmd in ("CAP REQ :twitch.tv/tags twitch.tv/commands", "PASS SCHMOOPIIE",
                        f"NICK {nick}", f"JOIN #{channel}"):  # fmt: skip
                sock.sendall(f"{cmd}\r\n".encode())
            backoff = 1.0
            buf = b""
            last_rx = last_ping = time.monotonic()
            while not stop.is_set():
                now = time.monotonic()
                # A dead connection (e.g. the internet dropping) is just silence; our
                # own PING every minute gets a PONG back on a live one.
                if now - last_rx > _SILENCE_S:
                    raise ConnectionError(f"no data from chat for {_SILENCE_S:.0f} s")
                if now - last_ping > _PING_EVERY_S:
                    sock.sendall(b"PING :buckclips\r\n")
                    last_ping = now
                try:
                    data = sock.recv(65536)
                except TimeoutError:
                    continue
                if not data:
                    raise ConnectionError("chat server closed the connection")
                last_rx = time.monotonic()
                buf += data
                *lines, buf = buf.split(b"\r\n")
                for raw_line in lines:
                    line = raw_line.decode("utf-8", errors="replace")
                    if line.startswith("PING"):
                        sock.sendall(("PONG" + line[4:] + "\r\n").encode())
                        continue
                    msg = parse_twitch_line(line)
                    if msg is not None:
                        sink.add(msg["wall"], msg["author"], msg["text"], msg["emotes"],
                                 msg["kind"])  # fmt: skip
            sock.close()
        except OSError as exc:
            if stop.is_set():
                break
            warn(f"Twitch chat disconnected ({exc}); reconnecting")
            stop.wait(backoff)
            backoff = min(backoff * 2, 30.0)


# --- YouTube ------------------------------------------------------------------------------


def parse_youtube_live_line(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Messages in one line of yt-dlp's live chat file, with their wall-clock times."""
    out = []
    actions = (row.get("replayChatItemAction") or {}).get("actions") or []
    for action in actions:
        item = (action.get("addChatItemAction") or {}).get("item") or {}
        for name, kind in _YT_RENDERERS.items():
            renderer = item.get(name)
            if renderer is None:
                continue
            usec = renderer.get("timestampUsec")
            if not usec:
                break
            text, emotes = _yt_text((renderer.get("message") or {}).get("runs") or [])
            author = renderer.get("authorExternalChannelId") or (
                renderer.get("authorName") or {}).get("simpleText", "")  # fmt: skip
            out.append({"wall": int(usec) / 1e6, "author": str(author), "text": text,
                        "emotes": emotes, "kind": kind})  # fmt: skip
            break
    return out


def _youtube_chat_worker(url: str, settings_json: str, out_template: str) -> None:
    """Child process: yt-dlp downloads the live chat, appending to its file as it goes."""
    from buckclips.config import Settings
    from buckclips.ingest.ytdlp import download_live_chat

    download_live_chat(url, Settings.model_validate_json(settings_json), Path(out_template))


def run_youtube_chat(url: str, settings: Settings, sink: ChatSink, stop: threading.Event,
                     warn: WarnFn, workdir: Path) -> None:  # fmt: skip
    """Follow a YouTube live chat until ``stop`` (or the stream ends)."""
    workdir.mkdir(parents=True, exist_ok=True)
    template = workdir / "youtube_chat.%(ext)s"
    proc = mp.get_context("spawn").Process(
        target=_youtube_chat_worker,
        args=(url, settings.model_dump_json(), str(template)),
        daemon=True,
    )
    proc.start()
    pos = 0
    pending = b""
    try:
        while not stop.is_set():
            # yt-dlp appends to "<name>.live_chat.json.part" while the stream is live.
            files = sorted(workdir.glob("youtube_chat*.live_chat.json*"))
            if files:
                with files[0].open("rb") as f:
                    f.seek(pos)
                    chunk = f.read()
                pos += len(chunk)
                *lines, pending = (pending + chunk).split(b"\n")
                for raw in lines:
                    try:
                        row = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    for msg in parse_youtube_live_line(row):
                        sink.add(msg["wall"], msg["author"], msg["text"], msg["emotes"],
                                 msg["kind"])  # fmt: skip
            if not proc.is_alive() and not files:
                warn("YouTube live chat isn't available for this stream")
                return
            stop.wait(1.0)
    finally:
        if proc.is_alive():
            proc.terminate()
            proc.join(5)


# --- common -------------------------------------------------------------------------------


def chat_source(url: str, platform: str) -> str | None:
    """Which live chat reader fits a stream: "twitch", "youtube" or None."""
    if twitch_channel(url) or platform.lower().startswith("twitch"):
        return "twitch"
    host = urlparse(url).netloc.lower()
    if "youtube.com" in host or "youtu.be" in host or platform.lower() == "youtube":
        return "youtube"
    return None


def start_chat(
    ws: Workspace,
    settings: Settings,
    url: str,
    platform: str,
    stop: threading.Event,
    warn: WarnFn,
) -> tuple[ChatSink, threading.Thread] | None:
    """Start the fitting chat reader in a background thread, or return None."""
    kind = chat_source(url, platform)
    sink = ChatSink(ws.path(CHAT_RAW))
    if kind == "twitch":
        channel = twitch_channel(url)
        if channel is None:
            return None
        target: Callable[[], None] = lambda: run_twitch_chat(channel, sink, stop, warn)  # noqa: E731
    elif kind == "youtube":
        workdir = ws.path("live/chat")
        target = lambda: run_youtube_chat(url, settings, sink, stop, warn, workdir)  # noqa: E731
    else:
        return None

    def guarded() -> None:
        try:
            target()
        except Exception as exc:  # chat is optional: never take the recording down
            warn(f"live chat stopped ({type(exc).__name__}: {exc})")

    thread = threading.Thread(target=guarded, name=f"chat-{kind}", daemon=True)
    thread.start()
    return sink, thread


def chat_log(ws: Workspace, start: float = 0.0, end: float | None = None) -> ChatLog:
    """Messages from ``chat_raw.jsonl`` on the stream timeline, in ``[start, end)``.

    Times are ``wall - session.wall_start``. Messages sent before the first recorded
    frame are dropped.
    """
    session = read_model(ws.path("live/session.json"), LiveSession)
    path = ws.path(CHAT_RAW)
    if session.wall_start is None or not path.exists():
        return ChatLog.new(available=False, source="live", note="no live chat recorded")
    messages = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        t = float(row["wall"]) - session.wall_start
        if t < start or (end is not None and t >= end):
            continue
        messages.append(ChatMessage(t=round(t, 3), author=row["author"], text=row["text"],
                                    emotes=row.get("emotes") or [],
                                    kind=ChatKind(row.get("kind", "message"))))  # fmt: skip
    messages.sort(key=lambda m: m.t)
    return ChatLog.new(available=bool(messages), source="live",
                       note=None if messages else "no chat messages in this stretch",
                       messages=messages)  # fmt: skip
