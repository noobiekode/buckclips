"""Progress events emitted by the runner and stages.

Front-ends (CLI progress bars, server SSE) subscribe with a callback; stages never
print directly.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ProgressKind(StrEnum):
    STARTED = "started"
    PROGRESS = "progress"
    WARNING = "warning"
    SKIPPED = "skipped"  # cache hit
    FINISHED = "finished"
    FAILED = "failed"


class ProgressEvent(BaseModel):
    """One progress update."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stage: str
    kind: ProgressKind
    fraction: float | None = Field(None, ge=0, le=1, description="Stage completion, if known.")
    message: str = ""


ProgressCallback = Callable[[ProgressEvent], None]


def ignore_progress(_event: ProgressEvent) -> None:
    """Default callback that drops events."""
