"""The Signal contract and the lazily-loaded inputs signals read."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import numpy as np
import numpy.typing as npt

from buckclips.models import ChatLog, MediaFiles, SourceInfo, Transcript
from buckclips.models.signals import SignalSeries
from buckclips.pipeline import read_model

if TYPE_CHECKING:
    from buckclips.config import Settings
    from buckclips.pipeline import Workspace

FloatArray = npt.NDArray[np.float64]


@dataclass
class SignalInputs:
    """Artifacts a signal may read, loaded on first access and shared."""

    workspace: Workspace
    settings: Settings
    hop_s: float

    @cached_property
    def source(self) -> SourceInfo:
        return read_model(self.workspace.path("source.json"), SourceInfo)

    @cached_property
    def media(self) -> MediaFiles:
        return read_model(self.workspace.path("media.json"), MediaFiles)

    @cached_property
    def transcript(self) -> Transcript | None:
        path = self.workspace.path("transcript.json")
        return read_model(path, Transcript) if path.exists() else None

    @cached_property
    def chat(self) -> ChatLog | None:
        path = self.workspace.path("chat.json")
        return read_model(path, ChatLog) if path.exists() else None

    @property
    def duration(self) -> float:
        return self.source.duration

    @property
    def n_bins(self) -> int:
        return int(np.ceil(self.duration / self.hop_s))

    def bin_of(self, t: float) -> int:
        """Index of the bin containing time ``t`` (clamped to the valid range)."""
        return int(min(max(t / self.hop_s, 0), self.n_bins - 1))


@runtime_checkable
class Signal(Protocol):
    """Computes one or more series. Plugins register under ``buckclips.signals``.

    ``compute`` returns every series it produces (one decode can feed several, e.g.
    motion and scene cuts). A series with ``available=False`` is valid output.
    """

    names: tuple[str, ...]

    def compute(self, inputs: SignalInputs) -> list[SignalSeries]: ...


def series(
    name: str,
    values: npt.ArrayLike,
    hop_s: float,
    *,
    unit: str = "",
    note: str | None = None,
    penalty: bool = False,
    events: list | None = None,  # type: ignore[type-arg]
    active: list[tuple[float, float]] | None = None,
) -> SignalSeries:
    """Build an available series, rounding values to keep JSON compact."""
    arr = np.nan_to_num(np.asarray(values, dtype=np.float64), nan=0.0)
    return SignalSeries.new(
        name=name,
        available=True,
        hop_s=hop_s,
        unit=unit,
        values=[round(float(v), 4) for v in arr],
        note=note,
        penalty=penalty,
        events=events or [],
        active=active,
    )


def mask_to_ranges(mask: npt.NDArray[np.bool_], hop_s: float) -> list[tuple[float, float]]:
    """Contiguous runs of ``True`` bins as ``[start, end)`` second ranges."""
    padded = np.concatenate([[False], mask, [False]]).astype(np.int8)
    edges = np.flatnonzero(np.diff(padded))
    return [
        (round(float(a) * hop_s, 3), round(float(b) * hop_s, 3))
        for a, b in zip(edges[::2], edges[1::2], strict=True)
    ]


def unavailable(name: str, hop_s: float, note: str) -> SignalSeries:
    return SignalSeries.new(name=name, available=False, hop_s=hop_s, note=note)
