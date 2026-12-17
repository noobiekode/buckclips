"""Pydantic models for every artifact buckclips writes.

These models are the documentation of the on-disk formats: each artifact file is
exactly ``Model.model_dump_json()`` of one of them. Bump ``SCHEMA_VERSION`` of a
model when its shape changes incompatibly.
"""

from buckclips.models.base import Artifact, TimeRange
from buckclips.models.chat import ChatKind, ChatLog, ChatMessage
from buckclips.models.edit_plan import (
    AudioPlan,
    Box,
    CaptionLook,
    CaptionPlan,
    ClipFormat,
    ClipMetadata,
    CropKey,
    EditPlan,
    FacecamInfo,
    Layout,
    PlanEntry,
    PlanIndex,
    Provenance,
    RangeFile,
    RenderedClip,
    RenderedClips,
    RenderSources,
)
from buckclips.models.live import Gap, LiveClip, LiveClips, LiveSession, SegmentRecord
from buckclips.models.manifest import Manifest, StageRecord, StageStatus
from buckclips.models.media import AudioStream, MediaInfo, VideoStream
from buckclips.models.package import ClipPackage, Packages
from buckclips.models.source import (
    Chapter,
    HeatmapPoint,
    LiveStatus,
    MediaFiles,
    SourceInfo,
    SourceKind,
)
from buckclips.models.transcript import Segment, Transcript, Word

__all__ = [
    "Artifact",
    "AudioPlan",
    "AudioStream",
    "Box",
    "CaptionLook",
    "CaptionPlan",
    "Chapter",
    "ChatKind",
    "ChatLog",
    "ChatMessage",
    "ClipFormat",
    "ClipMetadata",
    "ClipPackage",
    "CropKey",
    "EditPlan",
    "FacecamInfo",
    "Gap",
    "HeatmapPoint",
    "Layout",
    "LiveClip",
    "LiveClips",
    "LiveSession",
    "LiveStatus",
    "Manifest",
    "MediaFiles",
    "MediaInfo",
    "Packages",
    "PlanEntry",
    "PlanIndex",
    "Provenance",
    "RangeFile",
    "RenderSources",
    "RenderedClip",
    "RenderedClips",
    "Segment",
    "SegmentRecord",
    "SourceInfo",
    "SourceKind",
    "StageRecord",
    "StageStatus",
    "TimeRange",
    "Transcript",
    "VideoStream",
    "Word",
]
