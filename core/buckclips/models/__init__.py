"""Pydantic models for every artifact buckclips writes.

These models are the documentation of the on-disk formats: each artifact file is
exactly ``Model.model_dump_json()`` of one of them. Bump ``SCHEMA_VERSION`` of a
model when its shape changes incompatibly.
"""

from buckclips.models.base import Artifact, TimeRange
from buckclips.models.chat import ChatKind, ChatLog, ChatMessage
from buckclips.models.manifest import Manifest, StageRecord, StageStatus
from buckclips.models.media import AudioStream, MediaInfo, VideoStream
from buckclips.models.source import (
    Chapter,
    HeatmapPoint,
    LiveStatus,
    MediaFiles,
    SourceInfo,
    SourceKind,
)

__all__ = [
    "Artifact",
    "AudioStream",
    "Chapter",
    "ChatKind",
    "ChatLog",
    "ChatMessage",
    "HeatmapPoint",
    "LiveStatus",
    "Manifest",
    "MediaFiles",
    "MediaInfo",
    "SourceInfo",
    "SourceKind",
    "StageRecord",
    "StageStatus",
    "TimeRange",
    "VideoStream",
]
