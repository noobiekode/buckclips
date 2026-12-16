"""``package.json`` and ``clips/<id>/metadata.json``: publishing text and thumbnails."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact


class ClipPackage(BaseModel):
    """Everything needed to post one clip."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str = Field(description="Short, hooky title (also drawn on the thumbnail).")
    caption: str = Field(description="Post description.")
    hashtags: list[str] = Field(default_factory=list, description="Without '#'.")
    thumbnail: str | None = Field(None, description="Workspace-relative JPEG path.")
    thumbnail_time: float | None = Field(None, description="Source second the frame is from.")
    source: Literal["llm", "fallback"] = Field(
        description="Who wrote the text: the package model, or the no-key fallback."
    )
    key: str = Field(description="Changes when the clip or settings change; skips rework.")

    def hashtag_text(self) -> str:
        return " ".join(f"#{h}" for h in self.hashtags)


class Packages(Artifact):
    """``package.json``: one entry per rendered clip, in clip order."""

    clips: list[ClipPackage] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
