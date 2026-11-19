"""Pydantic models for every artifact buckclips writes.

These models are the documentation of the on-disk formats: each artifact file is
exactly ``Model.model_dump_json()`` of one of them. Bump ``SCHEMA_VERSION`` of a
model when its shape changes incompatibly.
"""

from buckclips.models.base import Artifact, TimeRange
from buckclips.models.manifest import Manifest, StageRecord, StageStatus
from buckclips.models.media import AudioStream, MediaInfo, VideoStream

__all__ = [
    "Artifact",
    "AudioStream",
    "Manifest",
    "MediaInfo",
    "StageRecord",
    "StageStatus",
    "TimeRange",
    "VideoStream",
]
