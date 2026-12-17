"""``plans/<id>.json``, ``ranges.json`` and ``clips/index.json`` (ADR 0004, 0023).

An :class:`EditPlan` is everything needed to render one clip. Its times are seconds
on the **source** timeline, so a plan stays valid however the media was obtained
(local file, full download or staged range downloads).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from buckclips.models.base import Artifact, TimeRange
from buckclips.models.transcript import Word


class ClipFormat(StrEnum):
    SHORT_9X16 = "short_9x16"
    LONG_16X9 = "long_16x9"

    @property
    def aspect(self) -> tuple[int, int]:
        """Output aspect ratio as ``(width, height)`` units."""
        return (9, 16) if self is ClipFormat.SHORT_9X16 else (16, 9)


class CropKey(BaseModel):
    """Where the crop window is centred at one moment.

    Between two keys the window pans linearly; before the first and after the last
    it holds still. Two keys at the same time are a hard cut from the first
    position to the second.
    """

    model_config = ConfigDict(extra="forbid")

    t: float = Field(ge=0, description="Source time in seconds.")
    x: float = Field(ge=0, le=1, description="Horizontal centre as a fraction of source width.")


class Box(BaseModel):
    """A rectangle as fractions of the source frame (resolution-independent)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def _inside(self) -> Self:
        if self.x + self.w > 1.0001 or self.y + self.h > 1.0001:
            raise ValueError("box extends outside the frame")
        return self

    @classmethod
    def from_pixels(cls, x: float, y: float, w: float, h: float, fw: int, fh: int) -> Box:
        """From pixel coordinates in an ``fw`` x ``fh`` frame (clamped to the frame)."""
        x0, y0 = max(0.0, x / fw), max(0.0, y / fh)
        x1, y1 = min(1.0, (x + w) / fw), min(1.0, (y + h) / fh)
        return cls(x=round(x0, 4), y=round(y0, 4), w=round(x1 - x0, 4), h=round(y1 - y0, 4))

    def to_pixels(self, fw: int, fh: int) -> tuple[int, int, int, int]:
        """``(x, y, w, h)`` in whole, even pixels of an ``fw`` x ``fh`` frame."""
        x, y = int(self.x * fw) // 2 * 2, int(self.y * fh) // 2 * 2
        w = min(fw - x, max(2, int(self.w * fw) // 2 * 2))
        h = min(fh - y, max(2, int(self.h * fh) // 2 * 2))
        return x, y, w, h


LayoutKind = Literal["fit", "crop", "stacked", "inset", "blur", "split"]
#: Layouts drawn without a moving crop window.
UNTRACKED = ("fit", "blur", "split")
CamPosition = Literal["top", "bottom", "top_left", "top_right"]
CamShape = Literal["rect", "circle"]


class Layout(BaseModel):
    """How source pixels become output pixels.

    ``fit``: scale the whole frame to fit the output and pad with black.
    ``crop``: cut a full-height window of the output aspect out of the source, its
    centre following ``crop_track``. Two keys at the same time are a hard cut (the
    speaker crop cuts between people).
    ``stacked`` (9:16): the facecam on top (``cam_share`` of the height), gameplay
    below, cropped full-height and following ``crop_track``.
    ``inset`` (9:16): gameplay as in ``crop``, with the facecam overlaid at the top.
    ``blur``: the whole frame, fitted to the output width, over a blurred, zoomed
    copy of itself (nothing is cut off; no black bars).
    ``split`` (9:16): two people in two stacked bands, each cut around one person
    (``people``, top band first). For a podcast or a video call with both on screen.

    ``cam_position`` places the cam: ``top`` or ``bottom`` for stacked; ``top``,
    ``top_left`` or ``top_right`` for inset. ``cam_shape`` ``circle`` draws an
    inset cam as a circle.
    """

    model_config = ConfigDict(extra="forbid")

    kind: LayoutKind
    crop_track: list[CropKey] = Field(
        default_factory=list, description="Keys in time order (crop, stacked, inset)."
    )
    tracking: Literal["center", "motion", "speaker", "manual"] | None = Field(
        None, description="How crop_track was made; informational."
    )
    facecam: Box | None = Field(None, description="Facecam rectangle (stacked, inset).")
    cam_share: float = Field(
        0.35, gt=0.1, lt=0.6, description="Stacked: share of the output height for the cam."
    )
    cam_position: CamPosition = Field("top", description="Where the cam goes (see above).")
    cam_shape: CamShape = Field("rect", description="Inset: a rectangle or a circle.")
    people: list[Box] = Field(
        default_factory=list,
        description="Split: the part of the frame shown in each band, top band first.",
    )

    @model_validator(mode="after")
    def _track_matches_kind(self) -> Self:
        if self.kind not in UNTRACKED and not self.crop_track:
            raise ValueError(f"a {self.kind} layout needs at least one crop_track key")
        if self.kind in ("stacked", "inset") and self.facecam is None:
            raise ValueError(f"a {self.kind} layout needs a facecam box")
        if self.kind == "stacked" and self.cam_position not in ("top", "bottom"):
            raise ValueError("a stacked cam goes at the top or the bottom")
        if self.kind == "inset" and self.cam_position == "bottom":
            raise ValueError("an inset cam goes at the top, top_left or top_right")
        if self.kind == "stacked" and self.cam_shape != "rect":
            raise ValueError("a stacked cam is a rectangle")
        if self.kind == "split" and len(self.people) != 2:
            raise ValueError("a split layout needs two people")
        times = [k.t for k in self.crop_track]
        if times != sorted(times):
            raise ValueError("crop_track keys must be in time order")
        return self


_HEX = r"^[0-9A-Fa-f]{6}$"


class CaptionLook(BaseModel):
    """Your own touches on top of a caption style; anything left out keeps the style's.

    Colours are RGB hex (``FFD400``). ``accent`` colours the word being spoken (or,
    in styles that box the active word, the box behind it). ``size`` scales the
    style's font size. ``font`` is a font family: the bundled ``Poppins ExtraBold``
    and ``Poppins SemiBold`` always work; another name works when that font is
    installed on the computer that renders.
    """

    model_config = ConfigDict(extra="forbid")

    font: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")
    text: str | None = Field(None, pattern=_HEX, description="Colour of the words.")
    accent: str | None = Field(None, pattern=_HEX, description="Colour of the active word.")
    outline: str | None = Field(None, pattern=_HEX, description="Outline colour.")
    size: float | None = Field(None, ge=0.6, le=1.6, description="Scale of the style's size.")
    uppercase: bool | None = None

    def is_empty(self) -> bool:
        return all(v is None for v in self.model_dump().values())


class CaptionPlan(BaseModel):
    """Words to burn in, in source time (ADR 0024).

    ``display`` optionally replaces each word's text one for one (e.g. romanized
    Hinglish for a Devanagari transcript, ADR 0022), keeping every word's timing.
    """

    model_config = ConfigDict(extra="forbid")

    style: str = Field("default", description='A caption style, or "default" for the setting.')
    look: CaptionLook | None = Field(None, description="Your colours, font and size on top.")
    words: list[Word] = Field(default_factory=list)
    display: list[str] | None = Field(
        None, description="Text shown for each word, same length as words; edit to fix typos."
    )
    display_source: Literal["llm", "rules", "mixed", "manual"] | None = Field(
        None,
        description="Who wrote display: the package model, the rule-based fallback, both "
        "(some batches fell back), or you.",
    )

    @model_validator(mode="after")
    def _display_matches_words(self) -> Self:
        if self.display is not None and len(self.display) != len(self.words):
            raise ValueError(
                f"captions.display has {len(self.display)} entries for {len(self.words)} words"
            )
        return self

    def shown_words(self) -> list[Word]:
        """Words with ``display`` text applied (empty strings drop a word)."""
        if self.display is None:
            return list(self.words)
        return [w.model_copy(update={"text": d}) for w, d in zip(self.words, self.display,
                                                                 strict=True)]  # fmt: skip


class AudioPlan(BaseModel):
    """EBU R128 loudness targets (two-pass ``loudnorm``)."""

    model_config = ConfigDict(extra="forbid")

    target_lufs: float = Field(le=0)
    true_peak_db: float = Field(le=0)
    lra: float = Field(gt=0)


class ClipMetadata(BaseModel):
    """Publishing text. Filled by the ``package`` stage (A10); editable by hand."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    caption: str | None = None
    hashtags: list[str] = Field(default_factory=list)


class Provenance(BaseModel):
    """Where the plan came from, so "why this clip?" can always be answered."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    score: float
    categories: list[str] = Field(default_factory=list)
    why_ref: str = Field(
        description='Pointer into selection.json, e.g. "selection.json#short/s03".'
    )


class EditPlan(Artifact):
    """``plans/<id>.json``: one clip, ready to render (ADR 0004)."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$", description="Also the output folder name.")
    format: ClipFormat
    segments: list[TimeRange] = Field(min_length=1, description="Played in this order.")
    layout: Layout
    captions: CaptionPlan | None = None
    audio: AudioPlan
    hook: str | None = Field(
        None,
        max_length=120,
        description="Line shown at the top of a short for its first seconds "
        "(captions.hook_s); written by the ranking model, editable.",
    )
    metadata: ClipMetadata = Field(default_factory=ClipMetadata)
    provenance: Provenance | None = None

    @property
    def duration(self) -> float:
        """Output length in seconds."""
        return sum(s.duration for s in self.segments)

    @property
    def span(self) -> TimeRange:
        """Smallest source range covering every segment."""
        return TimeRange(
            start=min(s.start for s in self.segments), end=max(s.end for s in self.segments)
        )


class PlanEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    path: str = Field(description="Workspace-relative path of the plan file.")
    format: ClipFormat
    score: float


class PlanIndex(Artifact):
    """``plans/index.json``: the plans written by the ``plan`` stage, best first."""

    plans: list[PlanEntry] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RangeFile(BaseModel):
    """A file holding full-quality frames for part of the source timeline."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="Workspace-relative, or absolute for a user's local file.")
    offset: float = Field(
        description="Source time at file time 0: source_t = file_t + offset. Measured by "
        "audio alignment for staged downloads."
    )
    start: float = Field(description="First source second the file covers.")
    end: float = Field(description="Last source second the file covers.")
    aligned: bool = Field(
        True, description="False when alignment failed and offset is the requested start."
    )

    def covers(self, r: TimeRange) -> bool:
        # 50 ms slack: container durations are rounded.
        return self.start <= r.start + 0.05 and r.end <= self.end + 0.05


class RenderSources(Artifact):
    """``ranges.json``: which file to render each plan from (ADR 0007, 0023)."""

    clips: dict[str, RangeFile] = Field(default_factory=dict)


class RenderedClip(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    path: str = Field(description="Workspace-relative path of the video.")
    format: ClipFormat
    width: int
    height: int
    fps: float
    duration: float
    encoder: str
    key: str = Field(description="Hash of plan + source + render settings; skips re-renders.")
    captions_burned: bool = False


class RenderedClips(Artifact):
    """``clips/index.json``: rendered videos, in plan order."""

    clips: list[RenderedClip] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class FacecamInfo(Artifact):
    """``facecam.json``: the streamer's webcam overlay, if any (ADR 0025)."""

    found: bool
    box: Box | None = None
    source: Literal["auto", "manual", "none"] = Field(
        "auto", description="auto = detected; manual = --facecam; none = disabled by the user."
    )
    confidence: float = Field(0.0, ge=0, le=1)
    face: Box | None = Field(None, description="The recurring face the box was grown from.")
    sides_with_border: int = Field(0, ge=0, le=4)
    frames_with_face: int = 0
    frames_used: int = 0
    reason: str = ""
    debug_image: str | None = Field(None, description="Workspace-relative annotated frame.")
