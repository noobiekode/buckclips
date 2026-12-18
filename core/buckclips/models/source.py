"""``source.json`` and ``media.json``: what we know about the input and where its media is."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact, TimeRange
from buckclips.models.media import MediaInfo


class SourceKind(StrEnum):
    URL = "url"
    LOCAL = "local"


class LiveStatus(StrEnum):
    """Mirrors yt-dlp's ``live_status``; ``None`` in the model means unknown."""

    NOT_LIVE = "not_live"
    WAS_LIVE = "was_live"
    IS_LIVE = "is_live"
    IS_UPCOMING = "is_upcoming"
    POST_LIVE = "post_live"  # stream ended, platform still processing the VOD


class Chapter(BaseModel):
    """A named section. On Twitch these are game changes, which make good long-clip
    boundaries."""

    model_config = ConfigDict(extra="forbid")

    start: float
    end: float
    title: str


class HeatmapPoint(BaseModel):
    """YouTube "most replayed" sample: ``value`` is normalised to 0..1."""

    model_config = ConfigDict(extra="forbid")

    start: float
    end: float
    value: float = Field(ge=0, le=1)


class SourceInfo(Artifact):
    """``source.json``: metadata about the input, from yt-dlp or ffprobe."""

    kind: SourceKind
    input: str = Field(description="URL or absolute local path as given by the user.")
    platform: str = Field(
        description='yt-dlp extractor key (e.g. "Youtube", "TwitchVod") or "local".'
    )
    video_id: str | None = None
    title: str
    uploader: str | None = None
    language: str | None = Field(
        None, description="Spoken language the platform reports (YouTube), if any."
    )
    duration: float = Field(gt=0, description="Seconds.")
    live_status: LiveStatus | None = None
    chapters: list[Chapter] = Field(default_factory=list)
    heatmap: list[HeatmapPoint] = Field(default_factory=list)
    thumbnail_url: str | None = None
    has_live_chat: bool = Field(False, description="yt-dlp reports a downloadable chat replay.")
    clip_range: TimeRange | None = Field(
        None,
        description="The part of the video being clipped, in seconds of the original "
        "(ingest.from_s/to_s). When set, duration, chapters and heatmap describe just "
        "that part, in project time (0 = its start).",
    )
    full_duration: float | None = Field(
        None, description="Length of the whole video when only part of it is clipped."
    )
    download_mode: Literal["full", "staged", "local"] = Field(
        description="How media is obtained for this project (ADR 0007)."
    )


class MediaFiles(Artifact):
    """``media.json``: analysis media produced by ``ingest.analysis``.

    Paths are workspace-relative except ``render_source`` for local inputs, which
    points at the user's original file (never copied).
    """

    audio: str = Field(description="16 kHz mono WAV of the main audio track.")
    proxy: str | None = Field(None, description="Low-res video for analysis; None if audio-only.")
    render_source: str | None = Field(
        None,
        description="Full-quality file for rendering. None in staged mode, where "
        "ranges are fetched after detection.",
    )
    source_media: MediaInfo | None = Field(
        None, description="ffprobe facts of the full-quality source, when available."
    )
    proxy_media: MediaInfo | None = None
    render_offset: float = Field(
        0.0,
        description="Seconds into render_source where project time 0 is (clipping "
        "only part of a video).",
    )
