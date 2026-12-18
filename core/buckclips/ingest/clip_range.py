"""Clip only part of a video: ``ingest.from_s`` / ``ingest.to_s`` (ADR 0039).

The part is cut out when the video comes in, and inside the project it *is* the
video: the analysis audio and proxy hold only that part, and every later stage
(transcription, signals, detection, planning, tracking) works in **project time**,
where 0 is the start of the part. Only the edges convert:

* ``ingest.probe`` records the part (``SourceInfo.clip_range``, in source time) and
  shifts the video's own metadata (chapters, "most replayed") into project time;
* ``ingest.analysis`` cuts the analysis media to the part (long videos: the whole
  low-res audio and video are downloaded, which is much faster than a ranged
  download, then cut);
* ``ingest.chat`` shifts chat replay messages;
* rendering reads the full-quality file at ``project time + from_s``
  (``MediaFiles.render_offset``, or ranged downloads asked for in source time);
* the app and the agent tools show clip times in source time.

So a 6-hour stream clipped from 1:20:00 to 2:05:00 transcribes and analyses 45
minutes, and costs as much AI as a 45-minute video.
"""

from __future__ import annotations

import re

from buckclips.config import Settings
from buckclips.ingest.errors import IngestError
from buckclips.models import ChatMessage, SourceInfo, TimeRange

MIN_PART_S = 30.0  # a shorter part can't hold a clip with any context
_CLOCK = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")
_UNITS = re.compile(r"(\d+(?:\.\d+)?)\s*([hms])")


def parse_time(text: str) -> float:
    """Seconds from ``1:20:00``, ``80:00``, ``4800``, ``1h20m`` or ``90s``.

    Raises:
        ValueError: Not a time.
    """
    t = text.strip().lower()
    if not t:
        raise ValueError("empty time")
    if re.fullmatch(r"\d+(?:\.\d+)?", t):
        return float(t)
    m = _CLOCK.match(t)
    if m:
        h, mi, s = m.groups()
        return int(h or 0) * 3600 + int(mi) * 60 + float(s)
    parts = _UNITS.findall(t)
    if parts and re.sub(r"[\d.\shms]", "", t) == "":
        scale = {"h": 3600, "m": 60, "s": 1}
        return sum(float(v) * scale[u] for v, u in parts)
    raise ValueError(f"not a time: {text!r} (use 1:20:00, 80:00, 4800 or 1h20m)")


def clock(seconds: float) -> str:
    """``1:20:00`` or ``4:05`` for a number of seconds."""
    s = round(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def wanted(settings: Settings) -> tuple[float, float | None] | None:
    """The part asked for in the settings: ``(from, to or None)``, or None for all of it."""
    a, b = settings.ingest.from_s, settings.ingest.to_s
    if a <= 0 and b <= 0:
        return None
    return a, (b if b > 0 else None)


def resolve(settings: Settings, duration: float) -> TimeRange | None:
    """The part to clip, checked against the video's length (None = all of it).

    Raises:
        IngestError: The part starts after the end, ends before it starts, or is
            shorter than ``MIN_PART_S``.
    """
    asked = wanted(settings)
    if asked is None:
        return None
    a, b = asked
    end = duration if b is None else min(b, duration)
    if a >= duration:
        raise IngestError(
            f"The part to clip starts at {clock(a)}, but the video is only {clock(duration)} long.",
            hint="Pick a start inside the video, or clear it to use the whole video.",
        )
    if end - a < MIN_PART_S:
        raise IngestError(
            f"The part to clip ({clock(a)} to {clock(end)}) is too short; it needs at "
            f"least {MIN_PART_S:.0f} seconds.",
            hint="Make the end later than the start.",
        )
    if a <= 0 and end >= duration:
        return None  # that is the whole video
    return TimeRange(start=round(a, 3), end=round(end, 3))


def apply(info: SourceInfo, part: TimeRange | None) -> SourceInfo:
    """``info`` as the project sees it: just ``part``, its metadata in project time."""
    if part is None:
        return info
    a, b = part.start, part.end
    chapters = [
        c.model_copy(update={"start": max(c.start, a) - a, "end": min(c.end, b) - a})
        for c in info.chapters
        if c.end > a and c.start < b
    ]
    heatmap = [
        h.model_copy(update={"start": max(h.start, a) - a, "end": min(h.end, b) - a})
        for h in info.heatmap
        if h.end > a and h.start < b
    ]
    return info.model_copy(
        update={
            "duration": round(b - a, 3),
            "full_duration": info.duration,
            "clip_range": part,
            "chapters": chapters,
            "heatmap": heatmap,
        }
    )


def shift_chat(messages: list[ChatMessage], part: TimeRange | None) -> list[ChatMessage]:
    """Chat messages inside ``part``, moved into project time."""
    if part is None:
        return messages
    return [
        m.model_copy(update={"t": round(m.t - part.start, 3)})
        for m in messages
        if part.start <= m.t < part.end
    ]


def offset(info: SourceInfo) -> float:
    """Seconds to add to a project time to get the time in the original video."""
    return info.clip_range.start if info.clip_range is not None else 0.0
