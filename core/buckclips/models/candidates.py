"""``timeline.json`` and ``candidates.json``: fused score and candidate clips with reasons."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact


class ClipKind(StrEnum):
    SHORT = "short"  # 15-90 s, 9:16
    LONG = "long"  # 5-10 min, 16:9


class SignalContribution(BaseModel):
    """How one signal contributed at a candidate's peak."""

    model_config = ConfigDict(extra="forbid")

    raw: float = Field(description="Raw value at the peak (signal's own unit).")
    unit: str = ""
    z: float = Field(description="Robust z-score against the stream's rolling baseline.")
    strength: float = Field(description="Clipped, scaled z in 0..1.")
    weight: float
    share: float = Field(description="Fraction of the fused score from this signal.")


class WhyRecord(BaseModel):
    """Everything needed to explain why a clip was chosen (logged to ``why.json``)."""

    model_config = ConfigDict(extra="forbid")

    peak_time: float
    fused_at_peak: float
    agreeing_signals: list[str] = Field(description="Signals above 0.5 strength at the peak.")
    contributions: dict[str, SignalContribution] = Field(default_factory=dict)
    static_penalty: float = 0.0
    chat_lag_s: float | None = None
    boundary_notes: list[str] = Field(default_factory=list)
    llm: dict[str, object] | None = Field(None, description="Filled by the LLM rerank stage.")
    vision: dict[str, object] | None = Field(None, description="Filled by vision review.")
    find: dict[str, object] | None = Field(
        None,
        description="How well the clip shows the moment asked for in detect.find: "
        "match (0..1), source (text or ai) and the words it was found in.",
    )


class Candidate(BaseModel):
    """A proposed clip."""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: ClipKind
    start: float
    end: float
    peak: float
    signal_score: float = Field(description="Score from signals alone (0..1).")
    score: float = Field(description="Final score after any LLM/vision adjustments (0..1).")
    categories: list[str] = Field(default_factory=list, description="e.g. funny, hype, fail.")
    why: WhyRecord

    @property
    def duration(self) -> float:
        return self.end - self.start


class Timeline(Artifact):
    """``timeline.json``: the normalised signals and the fused highlight score."""

    hop_s: float
    chat_lag_s: float | None
    weights: dict[str, float]
    strengths: dict[str, list[float]] = Field(description="Per-signal 0..1 strength series.")
    static: list[float] | None = None
    fused: list[float]


class Candidates(Artifact):
    """``candidates.json``: ranked candidates of both kinds."""

    short: list[Candidate] = Field(default_factory=list)
    long: list[Candidate] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class Selection(Artifact):
    """``selection.json``: the clips that will be rendered, best first."""

    short: list[Candidate] = Field(default_factory=list)
    long: list[Candidate] = Field(default_factory=list)
    llm_used: bool = False
    vision_used: bool = False
    partial_reason: str | None = Field(
        None, description="Why LLM review stopped early (e.g. budget reached)."
    )
    cost_usd: float = Field(0.0, description="LLM spend of this stage in USD.")
    notes: list[str] = Field(default_factory=list)
