"""Sub-scores behind a clip's score."""

from __future__ import annotations

from buckclips.detect.breakdown import PARTS, breakdown
from buckclips.models.candidates import SignalContribution, WhyRecord


def _c(strength: float, weight: float = 1.0) -> SignalContribution:
    return SignalContribution(raw=0.0, z=0.0, strength=strength, weight=weight, share=0.0)


def _why(
    contribs: dict[str, SignalContribution], llm: dict[str, object] | None = None
) -> WhyRecord:
    return WhyRecord(
        peak_time=10.0, fused_at_peak=0.8, agreeing_signals=[], contributions=contribs, llm=llm
    )


def test_each_part_takes_its_strongest_cue() -> None:
    why = _why(
        {
            "audio.loudness": _c(0.9),
            "audio.onset": _c(0.4),
            "video.motion": _c(0.2),
            "chat.velocity": _c(0.3),
            "chat.hype": _c(0.75),
            "external.heatmap": _c(0.5),
            "transcript.cues": _c(0.0),
        }
    )
    assert breakdown(why) == {"energy": 90, "chat": 75, "crowd": 50, "talk": 0}
    assert list(breakdown(why)) == [p for p in PARTS if p in breakdown(why)]


def test_missing_signals_are_left_out_not_zero() -> None:
    why = _why({"audio.loudness": _c(0.6), "chat.velocity": _c(1.0, weight=0.0)})
    assert breakdown(why) == {"energy": 60}


def test_ai_part_prefers_the_rerank_score() -> None:
    assert breakdown(_why({}, {"batch_score": 40}))["ai"] == 40
    assert breakdown(_why({}, {"batch_score": 40, "rank_score": 88}))["ai"] == 88
    assert "ai" not in breakdown(_why({}, {"reason": "funny"}))
    assert breakdown(_why({}, {"rank_score": 130}))["ai"] == 100


def test_the_app_and_mcp_get_the_breakdown() -> None:
    from buckclips.models.candidates import Candidate, ClipKind
    from buckclips_server import projects

    cand = Candidate(
        id="s01", kind=ClipKind.SHORT, start=0, end=20, peak=10, signal_score=0.8, score=0.8,
        why=_why({"audio.loudness": _c(0.7), "chat.hype": _c(0.95)}, {"rank_score": 81}),
    )  # fmt: skip
    view = projects._why(cand)
    assert view is not None
    assert view["breakdown"] == {"energy": 70, "chat": 95, "ai": 81}
