"""``signals/<name>.json``: one time series per highlight signal."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from buckclips.models.base import Artifact


class SignalEvent(BaseModel):
    """A point event a signal noticed (a scene cut, a burst of KEKW, …)."""

    model_config = ConfigDict(extra="forbid")

    t: float
    label: str
    value: float = 1.0


class SignalSeries(Artifact):
    """A raw (un-normalised) series sampled every ``hop_s`` seconds from t=0.

    ``values[i]`` describes the interval ``[i*hop_s, (i+1)*hop_s)``. Normalisation
    against the stream's own baseline happens in ``detect``, not here, so the raw
    numbers stay interpretable ("-18 dB", "12 messages/5 s").
    """

    name: str
    available: bool
    hop_s: float = Field(gt=0)
    unit: str = Field("", description='Human unit of the raw values, e.g. "dB".')
    values: list[float] = Field(default_factory=list)
    note: str | None = Field(None, description="Why the signal is unavailable, or caveats.")
    events: list[SignalEvent] = Field(default_factory=list)
    # Some signals are penalties (high = less interesting, e.g. a static BRB screen).
    penalty: bool = False
    active: list[tuple[float, float]] | None = Field(
        None,
        description="For gated signals (e.g. voice, only meaningful while someone talks): "
        "the [start, end) ranges in seconds where values are real. Outside them the value "
        "is filler; detection ignores it for the baseline and scores it as neutral.",
    )


class SignalIndex(Artifact):
    """``signals/index.json``: which signals exist for this project."""

    hop_s: float
    duration: float
    signals: dict[str, bool] = Field(description="Signal name -> available.")
