"""Finding a moment the user describes (detect.find, ADR 0038)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from buckclips.actions import run_overrides
from buckclips.config import DetectSettings, Settings, load_settings
from buckclips.detect import find as fm
from buckclips.detect.candidates import short_candidates, why_at
from buckclips.detect.fusion import fuse
from buckclips.detect.snap import EditPoints
from buckclips.models import Segment, Transcript
from buckclips.models.candidates import Candidate, ClipKind, WhyRecord
from buckclips.models.signals import SignalSeries

HOP = 0.5


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)


@pytest.fixture
def cfg(settings: Settings) -> DetectSettings:
    return settings.detect


def transcript(lines: list[tuple[float, str]]) -> Transcript:
    segs = [Segment(start=t, end=t + 4, text=f" {text}") for t, text in lines]
    return Transcript.new(language="en", backend="x", model="x", duration=600, segments=segs)


PODCAST = transcript(
    [
        (10, "welcome back to the show"),
        (40, "so tell me about love and seduction"),
        (60, "there was an english poet named Lord Byron"),
        (64, "and Byron was famous for his love affairs"),
        (90, "love is complicated for everyone"),
        (200, "anyway let's talk about power"),
        (300, "I clutched a one v four last night"),
    ]
)


# --- words -----------------------------------------------------------------------


def test_keywords_drop_filler_and_stem() -> None:
    assert fm.keywords("When he talks about Lord Byron's stories") == ["lord", "byron", "story"]
    assert fm.keywords("the moment when I clutched the 1v4") == ["clutch", "1v4"]
    assert fm.keywords("when, where, the") == []
    assert fm.keywords("जब वो हँसता है") == ["जब", "वो", "हँसता", "है"]  # Devanagari stays whole


def test_rare_words_find_the_moment() -> None:
    found = fm.text_matches(PODCAST, "the Lord Byron story")
    assert found and found[0].start == 60 and found[0].source == "text"
    # "love" alone is common in this transcript: it isn't enough for a match.
    assert all(m.start != 90 for m in fm.text_matches(PODCAST, "lord byron love"))


def test_a_phrase_said_word_for_word_is_a_full_match() -> None:
    found = fm.text_matches(PODCAST, "talk about power")
    assert found[0].start == 200 and found[0].score == 1.0


def test_stems_match_other_forms_of_a_word() -> None:
    assert fm.text_matches(PODCAST, "clutching")[0].start == 300


def test_nothing_found_without_words_or_a_transcript() -> None:
    assert fm.text_matches(PODCAST, "dragons") == []
    assert fm.text_matches(None, "Byron") == []
    assert fm.text_matches(PODCAST, "when the") == []


def test_matches_never_overlap() -> None:
    found = fm.pick_matches(
        [fm.Match(10, 20, 0.6, "text"), fm.Match(15, 25, 0.9, "text"), fm.Match(30, 40, 0.7, "ai")],
        limit=5,
    )
    assert [(m.start, m.score) for m in found] == [(15, 0.9), (30, 0.7)]


# --- candidates --------------------------------------------------------------------


def _fusion(cfg: DetectSettings, n: int = 1200, bump_at: int = 400) -> object:
    x = np.abs(np.random.default_rng(3).normal(0, 0.3, n)) + 5
    x[bump_at - 10 : bump_at + 10] += np.hanning(20) * 40
    series = SignalSeries.new(name="audio.loudness", available=True, hop_s=HOP,
                              values=[float(v) for v in x])  # fmt: skip
    return fuse({"audio.loudness": series}, cfg, n, HOP)


def test_a_found_moment_becomes_a_clip_around_it(cfg: DetectSettings) -> None:
    fusion = _fusion(cfg)
    m = fm.Match(60, 68, 0.9, "text", "there was an english poet named Lord Byron")
    points = EditPoints.build(PODCAST, [])
    c = fm.moment_candidate(m, "f01", fusion, cfg, points, 600,  # type: ignore[arg-type]
                            lambda p: why_at(fusion, p))  # type: ignore[arg-type]  # fmt: skip
    assert c is not None and c.id == "f01" and c.kind is ClipKind.SHORT
    assert c.start <= 60 and c.end >= 68  # the whole moment, with some context before
    assert cfg.short.min_s * 0.8 <= c.duration <= cfg.short.max_s
    assert c.why.find == {"match": 0.9, "source": "text", "text": m.text}
    assert fm.match_of(c) == 0.9


def test_moments_already_in_a_candidate_are_tagged_not_duplicated(cfg: DetectSettings) -> None:
    fusion = _fusion(cfg, bump_at=130)  # a loud peak at 65 s: over the Byron lines
    shorts = short_candidates(fusion, cfg, EditPoints.build(PODCAST, []), [], 600, 5)  # type: ignore[arg-type]
    peak = shorts[0]
    assert peak.start <= 60 and peak.end >= 68
    made: list[str] = []

    def make(m: fm.Match, cid: str) -> Candidate | None:
        made.append(cid)
        return fm.moment_candidate(m, cid, fusion, cfg, EditPoints.build(PODCAST, []), 600,  # type: ignore[arg-type]
                                   lambda p: why_at(fusion, p))  # type: ignore[arg-type]  # fmt: skip

    found = [fm.Match(60, 68, 0.9, "text", "Byron"), fm.Match(300, 304, 0.8, "text", "clutch")]
    out = fm.add_moments(shorts, found, prefix="f", make=make, max_overlap=0.25)
    assert peak.why.find and peak.why.find["match"] == 0.9  # tagged
    assert made == ["f01"]  # only the clutch, which no candidate shows, got a new clip
    new = [c for c in out if c.id == "f01"]
    assert new and new[0].start <= 300 <= new[0].end


def _cand(
    cid: str, signal: float, *, find: float | None = None, llm: int | None = None
) -> Candidate:
    why = WhyRecord(peak_time=0, fused_at_peak=signal, agreeing_signals=[])
    if find is not None:
        why.find = {"match": find, "source": "text", "text": "x"}
    if llm is not None:
        why.llm = {"batch_score": 50, "match": llm}
    return Candidate(id=cid, kind=ClipKind.SHORT, start=0, end=20, peak=5,
                     signal_score=signal, score=signal, why=why)  # fmt: skip


def test_the_model_s_match_wins_over_word_matching() -> None:
    assert fm.match_of(_cand("a", 0.5)) == 0.0
    assert fm.match_of(_cand("a", 0.5, find=0.7)) == 0.7
    assert fm.match_of(_cand("a", 0.5, find=0.7, llm=20)) == 0.2


# --- options -----------------------------------------------------------------------


def test_run_option_sets_the_description() -> None:
    assert run_overrides(find="  when I   clutch the 1v4 ") == {
        "detect": {"find": "when I clutch the 1v4"}
    }
    assert run_overrides(find="   ") == {}
    with pytest.raises(ValueError, match="300"):
        run_overrides(find="x" * 301)


def test_find_is_a_setting(settings: Settings) -> None:
    assert settings.detect.find == ""
    s = load_settings(overrides={"detect": {"find": "the boss fight"}}, environ={},
                      load_dotenv_file=False)  # fmt: skip
    assert s.detect.find == "the boss fight"
