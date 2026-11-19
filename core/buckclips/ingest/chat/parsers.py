"""Parse chat replay files into :class:`ChatMessage` lists.

Supported formats (auto-detected):

* **buckclips JSONL**: one ``{"t": seconds, "author": str, "text": str, "emotes": [...]}``
  per line. The simplest format to produce from any other tool.
* **TwitchDownloader JSON**: the ``chatdownload`` output of TwitchDownloaderCLI
  (``{"comments": [{"content_offset_seconds", "commenter", "message": {...}}]}``).
* **yt-dlp YouTube live_chat**: JSON Lines of raw YouTube actions with
  ``videoOffsetTimeMsec``. The renderer schema is undocumented, so every field
  access is defensive and unknown items are skipped.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from buckclips.models import ChatKind, ChatMessage


class ChatParseError(ValueError):
    """The file isn't a recognised chat format."""


def author_id(name: str) -> str:
    """Pseudonymise an author name: we only need to count distinct chatters."""
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


def _iter_json_lines(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue  # yt-dlp may leave a truncated last line on interruption
            if isinstance(obj, dict):
                yield obj


def parse_buckclips_jsonl(path: Path) -> list[ChatMessage]:
    out = []
    for row in _iter_json_lines(path):
        if "t" not in row or "text" not in row:
            continue
        out.append(
            ChatMessage(
                t=max(0.0, float(row["t"])),
                author=author_id(str(row.get("author", ""))),
                text=str(row["text"]),
                emotes=[str(e) for e in row.get("emotes") or []],
                kind=ChatKind(row.get("kind", "message")),
            )
        )
    return out


def parse_twitchdownloader(data: dict[str, Any]) -> list[ChatMessage]:
    out = []
    for comment in data.get("comments") or []:
        offset = comment.get("content_offset_seconds")
        if offset is None:
            continue
        commenter = comment.get("commenter") or {}
        name = commenter.get("name") or commenter.get("display_name") or ""
        message = comment.get("message") or {}
        text = message.get("body") or ""
        emotes = [
            str(frag.get("text"))
            for frag in message.get("fragments") or []
            if frag.get("emoticon") and frag.get("text")
        ]
        bits = int(message.get("bits_spent") or 0)
        out.append(
            ChatMessage(
                t=max(0.0, float(offset)),
                author=author_id(str(name)),
                text=str(text),
                emotes=emotes,
                kind=ChatKind.PAID if bits > 0 else ChatKind.MESSAGE,
            )
        )
    return out


_YT_RENDERERS = {
    "liveChatTextMessageRenderer": ChatKind.MESSAGE,
    "liveChatPaidMessageRenderer": ChatKind.PAID,
    "liveChatPaidStickerRenderer": ChatKind.PAID,
    "liveChatMembershipItemRenderer": ChatKind.MEMBERSHIP,
    "liveChatSponsorshipsGiftPurchaseAnnouncementRenderer": ChatKind.MEMBERSHIP,
}


def _yt_text(runs: Iterable[dict[str, Any]]) -> tuple[str, list[str]]:
    parts: list[str] = []
    emotes: list[str] = []
    for run in runs:
        if "text" in run:
            parts.append(str(run["text"]))
        elif "emoji" in run:
            emoji = run["emoji"] or {}
            shortcuts = emoji.get("shortcuts") or []
            name = shortcuts[0] if shortcuts else emoji.get("emojiId", "")
            if emoji.get("isCustomEmoji"):
                emotes.append(str(name).strip(":"))
                parts.append(str(name))
            else:
                # Unicode emoji: keep the character itself in the text
                parts.append(str(emoji.get("emojiId", "")))
    return "".join(parts), emotes


def parse_youtube_live_chat(rows: Iterable[dict[str, Any]]) -> list[ChatMessage]:
    out = []
    for row in rows:
        replay = row.get("replayChatItemAction") or {}
        offset_ms = replay.get("videoOffsetTimeMsec")
        if offset_ms is None:
            continue
        for action in replay.get("actions") or []:
            item = (action.get("addChatItemAction") or {}).get("item") or {}
            for renderer_name, kind in _YT_RENDERERS.items():
                renderer = item.get(renderer_name)
                if renderer is None:
                    continue
                runs = (renderer.get("message") or {}).get("runs") or []
                text, emotes = _yt_text(runs)
                author = renderer.get("authorExternalChannelId") or (
                    renderer.get("authorName") or {}
                ).get("simpleText", "")
                out.append(
                    ChatMessage(
                        t=max(0.0, int(offset_ms) / 1000.0),
                        author=author_id(str(author)),
                        text=text,
                        emotes=emotes,
                        kind=kind,
                    )
                )
                break
    return out


def parse_chat_file(path: Path) -> tuple[str, list[ChatMessage]]:
    """Detect the format of ``path`` and parse it.

    Returns:
        ``(format_name, messages sorted by time)``.

    Raises:
        ChatParseError: Unrecognised or empty format.
    """
    with path.open(encoding="utf-8") as fh:
        head = fh.read(4096)
    stripped = head.lstrip()
    if not stripped:
        raise ChatParseError(f"{path} is empty")

    fmt: str
    messages: list[ChatMessage]
    if stripped.startswith("{") and '"comments"' in head:
        data = json.loads(path.read_text(encoding="utf-8"))
        fmt, messages = "twitchdownloader", parse_twitchdownloader(data)
    elif "replayChatItemAction" in head:
        fmt, messages = "youtube_live_chat", parse_youtube_live_chat(_iter_json_lines(path))
    elif stripped.startswith("{") and '"t"' in head:
        fmt, messages = "buckclips_jsonl", parse_buckclips_jsonl(path)
    else:
        raise ChatParseError(
            f"{path}: unrecognised chat format. Supported: buckclips JSONL, "
            "TwitchDownloader JSON, yt-dlp YouTube live_chat.json."
        )
    messages.sort(key=lambda m: m.t)
    return fmt, messages
