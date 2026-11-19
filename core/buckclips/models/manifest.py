"""The workspace manifest: per-stage status and cache keys."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact


class StageStatus(StrEnum):
    """Lifecycle of a stage within a workspace."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    PARTIAL = "partial"  # finished with degraded output (e.g. LLM budget reached)


class StageRecord(BaseModel):
    """What the runner knows about one stage's last execution."""

    model_config = ConfigDict(extra="forbid")

    status: StageStatus = StageStatus.PENDING
    cache_key: str | None = Field(None, description="Hash of inputs + config + stage version.")
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_s: float | None = None
    error: str | None = Field(None, description="Short error message if the stage failed.")
    warnings: list[str] = Field(default_factory=list)


class Manifest(Artifact):
    """``manifest.json``: the index of a project workspace."""

    project_id: str
    created_at: datetime
    source: str | None = Field(None, description="URL or local path the project was made from.")
    stages: dict[str, StageRecord] = Field(default_factory=dict)
