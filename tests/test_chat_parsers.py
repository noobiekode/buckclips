import json
from pathlib import Path

import pytest

from buckclips.ingest.chat import ChatParseError, author_id, parse_chat_file
from buckclips.models import ChatKind


def test_buckclips_jsonl(tmp_path: Path) -> None:
    f = tmp_path / "chat"
    f.write_text(
        '{"t": 5.5, "author": "a", "text": "KEKW", "emotes": ["KEKW"]}\n'
        "\n"
        '{"t": 1, "author": "b", "text": "hi"}\n'
        '{"broken": \n'
    )
    fmt, msgs = parse_chat_file(f)
    assert fmt == "buckclips_jsonl"
    assert [m.t for m in msgs] == [1.0, 5.5]  # sorted, broken line skipped
    assert msgs[1].emotes == ["KEKW"]
    assert msgs[0].author == author_id("b")  # pseudonymised, never the raw name


def test_twitchdownloader_json(tmp_path: Path) -> None:
    data = {
        "streamer": {"name": "someone"},
        "comments": [
            {
                "content_offset_seconds": 12.0,
                "commenter": {"display_name": "Viewer", "name": "viewer"},
                "message": {
                    "body": "LUL nice",
                    "bits_spent": 0,
                    "fragments": [
                        {"text": "LUL", "emoticon": {"emoticon_id": "425618"}},
                        {"text": " nice", "emoticon": None},
                    ],
                },
            },
            {
                "content_offset_seconds": 3.0,
                "commenter": {"name": "rich"},
                "message": {"body": "cheer100", "bits_spent": 100, "fragments": []},
            },
            {"commenter": {"name": "x"}, "message": {"body": "no offset"}},
        ],
    }
    f = tmp_path / "chat"
    f.write_text(json.dumps(data))
    fmt, msgs = parse_chat_file(f)
    assert fmt == "twitchdownloader"
    assert len(msgs) == 2
    assert msgs[0].kind is ChatKind.PAID and msgs[0].t == 3.0
    assert msgs[1].emotes == ["LUL"]


def _yt_row(offset_ms: int, renderer: str, runs: list[dict[str, object]]) -> str:
    item = {
        renderer: {
            "message": {"runs": runs},
            "authorName": {"simpleText": "Fan"},
            "authorExternalChannelId": "UC123",
        }
    }
    return json.dumps(
        {
            "replayChatItemAction": {
                "actions": [{"addChatItemAction": {"item": item}}],
                "videoOffsetTimeMsec": str(offset_ms),
            }
        }
    )


def test_youtube_live_chat(tmp_path: Path) -> None:
    lines = [
        _yt_row(
            2500,
            "liveChatTextMessageRenderer",
            [
                {"text": "lol "},
                {"emoji": {"emojiId": "UCx/abc", "shortcuts": [":kekw:"], "isCustomEmoji": True}},
                {"emoji": {"emojiId": "😂", "shortcuts": [":joy:"]}},
            ],
        ),
        _yt_row(9000, "liveChatPaidMessageRenderer", [{"text": "take my money"}]),
        _yt_row(9500, "liveChatViewerEngagementMessageRenderer", [{"text": "ignored"}]),
        json.dumps({"something": "else"}),
    ]
    f = tmp_path / "x.live_chat.json"
    f.write_text("\n".join(lines))
    fmt, msgs = parse_chat_file(f)
    assert fmt == "youtube_live_chat"
    assert len(msgs) == 2
    assert msgs[0].t == 2.5
    assert msgs[0].text == "lol :kekw:😂"
    assert msgs[0].emotes == ["kekw"]
    assert msgs[1].kind is ChatKind.PAID


def test_unknown_format(tmp_path: Path) -> None:
    f = tmp_path / "chat.txt"
    f.write_text("hello world")
    with pytest.raises(ChatParseError):
        parse_chat_file(f)
