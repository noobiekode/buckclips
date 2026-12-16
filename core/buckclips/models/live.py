"""``live/session.json`` and ``live/segments.jsonl``: a live recording (ADR 0027).

A live session has one continuous **stream timeline** in seconds, starting at 0 with
the first recorded frame; it plays the role that source seconds play for a VOD.
Reconnects add gaps to that timeline instead of restarting it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact


class SegmentRecord(BaseModel):
    """One recorded segment (a line of ``segments.jsonl``)."""

    model_config = ConfigDict(extra="forbid")

    index: int
    file: str = Field(description="Workspace-relative path of the .ts segment.")
    start: float = Field(description="Stream time of the segment's first frame (s).")
    end: float = Field(description="Stream time just after its last frame (s).")
    run: int = Field(description="Recorder run (increments after each reconnect).")
    deleted: bool = Field(False, description="Removed by the disk cap.")


class Gap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: float
    end: float
    reason: str


class LiveSession(Artifact):
    """``live/session.json``: what is being recorded and how it's going."""

    source: str = Field(description="The URL, or rtmp://127.0.0.1:<port>/live for OBS.")
    mode: Literal["url", "rtmp"]
    title: str = ""
    channel: str | None = None
    platform: str = ""
    status: Literal["starting", "recording", "reconnecting", "ended", "stopped", "failed"]
    started_at: datetime
    ended_at: datetime | None = None
    recorded_s: float = Field(0.0, description="Stream time covered so far.")
    wall_start: float | None = Field(
        None,
        description="Unix time (s) of stream time 0, measured when the first segment "
        "arrived; places wall-clock chat messages on the stream timeline.",
    )
    chat_messages: int = Field(0, description="Live chat messages received so far.")
    segments: int = 0
    runs: int = 0
    gaps: list[Gap] = Field(default_factory=list)
    disk_bytes: int = 0
    end_reason: str | None = None


class LiveClip(BaseModel):
    """A clip made during a live session (one entry of ``live/clips.json``)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description='"d003" for drafts, "w002-s01" for smart-window clips.')
    kind: Literal["draft", "final", "manual"] = Field(
        description="draft: from a spike; final: from a smart window; manual: you asked "
        "(manual clips are never dropped by a window)."
    )
    start: float = Field(description="Stream time (s).")
    end: float
    trigger: str = Field("", description='What made it: "chat", "audio", "window", "manual".')
    project: str = Field(description="Workspace-relative folder of the clip's project.")
    video: str | None = Field(None, description="Workspace-relative path of the video.")
    title: str | None = None
    status: Literal["rendering", "ready", "confirmed", "dropped", "failed"] = "rendering"
    note: str | None = None


class LiveClips(Artifact):
    """``live/clips.json``: every clip made during the session, newest last."""

    clips: list[LiveClip] = Field(default_factory=list)
    windows_done: int = 0
    spent_usd: float = 0.0
