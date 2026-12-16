"""``chat.json``: chat replay normalised from any source (ADR 0008)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact


class ChatKind(StrEnum):
    MESSAGE = "message"
    PAID = "paid"  # Super Chat, cheer, etc.
    MEMBERSHIP = "membership"  # subs, gifted subs, memberships
    SYSTEM = "system"


class ChatMessage(BaseModel):
    """One chat event at a time offset from the start of the VOD."""

    model_config = ConfigDict(extra="forbid")

    t: float = Field(ge=0, description="Seconds from the start of the video.")
    author: str = Field(
        description="Stable pseudonymous author id (hash), used to count unique chatters."
    )
    text: str
    emotes: list[str] = Field(default_factory=list, description="Emote names in the message.")
    kind: ChatKind = ChatKind.MESSAGE


class ChatLog(Artifact):
    """``chat.json``. Always written; ``available`` is False when there is no chat, so
    downstream stages have a stable input and can renormalise signal weights."""

    available: bool
    source: str = Field(description='Where the chat came from, e.g. "file:twitchdownloader".')
    note: str | None = Field(None, description="Why chat is unavailable, or caveats.")
    messages: list[ChatMessage] = Field(default_factory=list)
