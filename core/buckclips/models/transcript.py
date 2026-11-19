"""``transcript.json``: speech with word-level timings, from any backend."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact


class Word(BaseModel):
    """One word. ``text`` keeps its leading space when the backend provides one, so
    joining words reproduces the original spacing."""

    model_config = ConfigDict(extra="forbid")

    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str
    prob: float | None = Field(None, ge=0, le=1, description="Recogniser confidence.")


class Segment(BaseModel):
    """A run of speech (roughly a sentence or phrase)."""

    model_config = ConfigDict(extra="forbid")

    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str
    words: list[Word] = Field(default_factory=list)
    no_speech_prob: float | None = None
    avg_logprob: float | None = None
    compression_ratio: float | None = None


class Transcript(Artifact):
    """``transcript.json``."""

    language: str | None = Field(None, description="ISO 639-1 code detected or forced.")
    backend: str
    model: str
    duration: float = Field(description="Duration of the transcribed audio in seconds.")
    segments: list[Segment] = Field(default_factory=list)
    dropped_segments: int = Field(0, description="Segments removed as likely hallucinations.")

    def words(self) -> list[Word]:
        """All words in time order."""
        return [w for s in self.segments for w in s.words]

    def text(self) -> str:
        return " ".join(s.text.strip() for s in self.segments)
