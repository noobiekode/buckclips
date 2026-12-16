"""Shared building blocks for artifact models."""

from __future__ import annotations

from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Artifact(BaseModel):
    """Base class for top-level artifact files.

    Every artifact carries ``schema_version`` so readers can detect files written
    by an incompatible version and treat them as a cache miss instead of crashing.
    """

    model_config = ConfigDict(extra="forbid")

    SCHEMA_VERSION: ClassVar[int] = 1
    schema_version: int = Field(default=1, description="Format version of this artifact.")

    @model_validator(mode="after")
    def _check_version(self) -> Self:
        if self.schema_version != self.SCHEMA_VERSION:
            raise ValueError(
                f"{type(self).__name__} schema_version {self.schema_version} "
                f"!= supported {self.SCHEMA_VERSION}"
            )
        return self

    @classmethod
    def new(cls, **data: object) -> Self:
        """Construct with the current schema version filled in."""
        return cls.model_validate({"schema_version": cls.SCHEMA_VERSION, **data})


class TimeRange(BaseModel):
    """A half-open interval ``[start, end)`` in seconds on the source timeline."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    start: float = Field(ge=0, description="Start time in seconds.")
    end: float = Field(description="End time in seconds (exclusive).")

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError(f"end ({self.end}) must be greater than start ({self.start})")
        return self

    @property
    def duration(self) -> float:
        """Length in seconds."""
        return self.end - self.start

    def overlap(self, other: TimeRange) -> float:
        """Seconds shared with ``other`` (0 if disjoint)."""
        return max(0.0, min(self.end, other.end) - max(self.start, other.start))
