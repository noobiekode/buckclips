"""Sub-scores behind a clip's score: what kind of moment it is, in 0-100 parts.

The final score says *how good* a clip is; the breakdown says *why*, in terms a
streamer recognises. Each part is the strongest cue of its kind at the clip's
peak, read from the ``why`` record the detect stage already writes, so every
project (old ones too) gets a breakdown without re-running anything.

* ``energy``: loudness, screams and sudden sounds, motion and scene cuts.
* ``chat``: how fast chat moved and how hyped it was.
* ``crowd``: what viewers did afterwards (viewer clips, "most replayed").
* ``talk``: what was said (transcript cues).
* ``ai``: the language model's own score, when one reviewed the clip.

A part is left out when none of its signals was available for the stream
(no chat replay means no ``chat`` part), so a missing signal never reads as a 0.
"""

from __future__ import annotations

from buckclips.models.candidates import WhyRecord

#: Breakdown parts, in display order, and the signal-name prefixes that feed them.
PARTS: dict[str, tuple[str, ...]] = {
    "energy": ("audio.", "video."),
    "chat": ("chat.",),
    "crowd": ("external.",),
    "talk": ("transcript.", "text."),
}


def _pct(x: float) -> int:
    return round(max(0.0, min(1.0, x)) * 100)


def breakdown(why: WhyRecord) -> dict[str, int]:
    """0-100 sub-scores for one clip, in :data:`PARTS` order, then ``ai``."""
    out: dict[str, int] = {}
    for part, prefixes in PARTS.items():
        strengths = [
            c.strength
            for name, c in why.contributions.items()
            if c.weight > 0 and name.startswith(prefixes)
        ]
        if strengths:
            out[part] = _pct(max(strengths))
    llm = why.llm or {}
    ai = llm.get("rank_score", llm.get("batch_score"))
    if isinstance(ai, int | float) and not isinstance(ai, bool):
        out["ai"] = _pct(float(ai) / 100)
    return out
