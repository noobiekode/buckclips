"""What kind of video a run is about, for the prompts that judge and describe clips.

buckclips started with gaming streams, and its prompts assumed every video was one:
a podcast got "mid-stream" captions and #gaming tags. The detection preset says what
the user told us ("chatting" is talk; the game presets are gaming); with the default
preset the model works it out from the title and what is said.
"""

from __future__ import annotations

from typing import Literal

Kind = Literal["gaming", "talk"]

_PRESET_KIND: dict[str, Kind] = {
    "chatting": "talk",
    "fps": "gaming",
    "moba": "gaming",
    "horror": "gaming",
}

_LIVE = {"is_live", "was_live", "post_live"}


def video_kind(preset: str | None) -> Kind | None:
    """The kind the user picked, or None when it's for the model to tell."""
    return _PRESET_KIND.get(preset or "")


def is_gaming(preset: str | None, title: str) -> bool:
    """Best guess without a model (for fallback hashtags): the preset, else the title."""
    kind = video_kind(preset)
    if kind is not None:
        return kind == "gaming"
    t = title.lower()
    return any(w in t for w in ("gameplay", "walkthrough", "playthrough", " gta", "minecraft",
                                "valorant", "fortnite", "elden", "ranked", "speedrun"))  # fmt: skip


def video_lines(
    title: str,
    uploader: str | None = None,
    live_status: str | None = None,
    preset: str | None = None,
) -> list[str]:
    """Prompt lines naming the video and what kind it is."""
    lines = [f"Video: {title}" + (f" (channel: {uploader})" if uploader else "")]
    lines.append(
        "It was a livestream."
        if live_status in _LIVE
        else "It is an uploaded video (not necessarily a livestream)."
    )
    kind = video_kind(preset)
    if kind == "gaming":
        lines.append("Kind of video (set by the user): a gaming stream or gaming video.")
    elif kind == "talk":
        lines.append(
            "Kind of video (set by the user): talk, such as a podcast, interview, "
            "just-chatting or IRL stream. It is not about a video game."
        )
    else:
        lines.append(
            "Kind of video: work it out from the title and what is said (a gaming stream, "
            "a podcast or interview, a talk, a vlog, a sports or IRL stream...). Never "
            "assume it is gaming or a livestream unless the title or the words show it."
        )
    return lines
