from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from buckclips.config import DetectSettings, Settings, load_settings
from buckclips.detect import DETECT_CANDIDATES, fuse, pick_peaks, robust_z
from buckclips.detect.candidates import (
    auto_long_count,
    auto_short_count,
    long_candidates,
    short_candidates,
)
from buckclips.detect.fusion import Fusion, estimate_chat_lag, shift_earlier
from buckclips.detect.snap import EditPoints, snap
from buckclips.ingest import INGEST_STAGES
from buckclips.media import find_tools
from buckclips.models import Chapter, Segment, Transcript, Word
from buckclips.models.candidates import Candidates
from buckclips.models.signals import SignalSeries
from buckclips.pipeline import read_model, run_pipeline, write_model
from buckclips.project import open_project
from buckclips.signals import SIGNALS
from buckclips.testing.synth import SynthSpec, make_chat, make_stream

HOP = 0.5


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(
        overrides={"paths": {"workspace_root": str(tmp_path / "projects")}},
        user_config=tmp_path / "x",
        environ={},
        load_dotenv_file=False,
    )


@pytest.fixture
def cfg(settings: Settings) -> DetectSettings:
    return settings.detect


def _series(name: str, values: np.ndarray, **kw: object) -> SignalSeries:
    return SignalSeries.new(name=name, available=True, hop_s=HOP,
                            values=[float(v) for v in values], **kw)  # fmt: skip


def _noise(n: int, seed: int = 0, level: float = 1.0) -> np.ndarray:
    return np.abs(np.random.default_rng(seed).normal(0, level, n)) + 5


# --- normalisation -----------------------------------------------------------


def test_robust_z_spike_stands_out_and_baseline_ignores_it() -> None:
    x = _noise(2000)
    x[1000] += 50
    z = robust_z(x, 600)
    assert z[1000] > 20
    assert abs(np.median(z)) < 0.5


def test_sparse_signal_floor_prevents_infinite_z() -> None:
    x = np.zeros(2000)
    x[500] = 1.0  # a single chat message in an otherwise silent chat
    x[1500:1510] = 8.0  # a real burst
    z = robust_z(x, 600)
    assert np.isfinite(z).all()
    assert z[1505] > z[500]


def test_chat_lag_is_estimated(cfg: DetectSettings) -> None:
    n = 4000
    ref = np.zeros(n)
    chat = np.zeros(n)
    rng = np.random.default_rng(3)
    for t in rng.choice(np.arange(50, n - 50), 15, replace=False):
        ref[t : t + 4] = 1.0
        chat[t + 14 : t + 22] = 1.0  # chat arrives 7 s (14 bins) later
    lag, note = estimate_chat_lag(chat, ref, HOP, cfg)
    assert lag == pytest.approx(7.0, abs=0.5), note
    assert list(shift_earlier(np.arange(5.0), 2)) == [2, 3, 4, 4, 4]


# --- fusion ------------------------------------------------------------------


def test_weights_renormalise_over_available_signals(cfg: DetectSettings) -> None:
    n = 1200
    loud = _noise(n, 1)
    loud[600:610] += 40
    signals = {
        "audio.loudness": _series("audio.loudness", loud),
        "chat.velocity": SignalSeries.new(name="chat.velocity", available=False, hop_s=HOP),
    }
    f = fuse(signals, cfg, n, HOP)
    assert set(f.weights) == {"audio.loudness"}
    assert f.chat_lag_s is None
    assert 600 <= int(np.argmax(f.fused)) <= 610


def test_agreement_bonus_and_static_penalty(cfg: DetectSettings) -> None:
    n = 1200
    a, b = _noise(n, 1), _noise(n, 2)
    a[300:310] += 40  # only one signal fires here
    a[800:810] += 40  # both fire here
    b[800:810] += 40
    static = np.zeros(n)
    signals = {
        "audio.loudness": _series("audio.loudness", a),
        "video.motion": _series("video.motion", b),
        "video.static": _series("video.static", static, penalty=True),
    }
    f = fuse(signals, cfg, n, HOP)
    # one strong signal gets its weight share (1.0/1.4); two get full strength plus
    # the agreement bonus (×1.15): together ~1.6× the single-signal score
    assert f.fused[805] > 1.4 * f.fused[305]
    assert set(f.agreeing(805)) == {"audio.loudness", "video.motion"}

    static[800:810] = 1.0
    signals["video.static"] = _series("video.static", static, penalty=True)
    penalised = fuse(signals, cfg, n, HOP)
    assert penalised.unsmoothed[805] < f.unsmoothed[805] * 0.5


# --- candidates --------------------------------------------------------------


def test_pick_peaks_respects_min_gap() -> None:
    h = np.zeros(100)
    h[[10, 12, 50, 52, 90]] = [5, 4, 3, 6, 1]
    assert pick_peaks(h, 5, 10) == [52, 10, 90]


def test_snap_prefers_cut_then_pause_and_never_lands_in_a_word() -> None:
    words = [Word(start=9.0, end=9.6, text=" a"), Word(start=10.5, end=11.2, text=" b")]
    seg = Segment(start=9.0, end=11.2, text=" a b", words=words)
    t = Transcript.new(backend="x", model="x", duration=60, segments=[seg])
    points = EditPoints.build(t, cuts=[12.0])
    assert snap(10.6, points, 3, is_start=True)[0] == 12.0  # cut wins
    no_cut = EditPoints.build(t, cuts=[])
    assert snap(10.6, no_cut, 3, is_start=True)[0] == pytest.approx(10.05)  # pause midpoint
    moved, note = snap(10.8, EditPoints.build(t, []), 0.0, is_start=False)
    assert moved == pytest.approx(11.3) and "out of a word" in note


def _fusion_with_bump(cfg: DetectSettings, n: int, centre: int, width: int = 20) -> Fusion:
    x = _noise(n, 5, 0.3)
    x[centre - width // 2 : centre + width // 2] += np.hanning(width) * 40
    return fuse({"audio.loudness": _series("audio.loudness", x)}, cfg, n, HOP)


def test_short_candidate_has_build_up_and_valid_length(cfg: DetectSettings) -> None:
    n = 2400  # 20 min
    f = _fusion_with_bump(cfg, n, 1200)  # peak at 600 s
    cands = short_candidates(f, cfg, EditPoints.build(None, []), [], n * HOP, 5)
    top = cands[0]
    assert top.start < 600 - cfg.short.pre_roll_min_s + 0.01
    assert top.end > 600 + cfg.short.post_roll_min_s - 0.01
    assert cfg.short.min_s * 0.8 <= top.duration <= cfg.short.max_s
    assert "audio.loudness" in top.why.contributions
    assert top.why.contributions["audio.loudness"].share == pytest.approx(1.0)


def test_long_candidates_split_at_static_screens_and_chapters(cfg: DetectSettings) -> None:
    n = 3600 * 2  # 1 hour
    x = _noise(n, 7)
    for burst in (900, 2600, 4500, 6500):
        x[burst : burst + 20] += 30
    static = np.zeros(n)
    static[3000:3100] = 1  # a 50 s lobby at 25:00
    f = fuse(
        {"audio.loudness": _series("audio.loudness", x),
         "video.static": _series("video.static", static, penalty=True)},
        cfg, n, HOP,
    )  # fmt: skip
    chapters = [Chapter(start=0, end=2400, title="A"), Chapter(start=2400, end=3600, title="B")]
    longs = long_candidates(f, cfg, EditPoints.build(None, []), [], chapters, 3600, 10)
    assert longs
    for c in longs:
        assert cfg.long.min_s * 0.95 <= c.duration <= cfg.long.max_s + 10
        assert not (c.start < 1500 < c.end)  # never spans the lobby (1500-1550 s)
        assert not (c.start < 2400 - 5 < 2400 + 5 < c.end)  # nor the game change


def test_auto_counts() -> None:
    assert auto_short_count(10 * 60) == 4
    assert auto_short_count(6 * 3600) == 15
    assert auto_long_count(3 * 60) == 0
    assert auto_long_count(3 * 3600) == 4


# --- end to end ----------------------------------------------------------------


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_detect_finds_synthetic_highlights(tmp_path: Path, settings: Settings) -> None:
    spec = SynthSpec(duration=150, bursts=((40.0, 44.0), (110.0, 113.0)), width=640, height=360)
    video = make_stream(find_tools(), tmp_path / "s.mp4", spec)
    chat = make_chat(tmp_path / "chat.jsonl", spec)
    ws = open_project(str(video), settings, chat_file=chat)
    run_pipeline(ws, settings, INGEST_STAGES)
    write_model(ws.path("transcript.json"),
                Transcript.new(backend="none", model="none", duration=spec.duration))  # fmt: skip
    run_pipeline(ws, settings, [SIGNALS, DETECT_CANDIDATES])

    cands = read_model(ws.path("candidates.json"), Candidates)
    top_two = sorted(cands.short, key=lambda c: -c.score)[:2]
    for start, end in spec.bursts:
        assert any(c.start <= start and end <= c.end for c in top_two), (start, end, top_two)
    best = top_two[0]
    assert len(best.why.agreeing_signals) >= 2  # audio + motion (+ chat) agree
    assert "funny" in best.categories or "hype" in best.categories or "shock" in best.categories
    html = ws.path("timeline.html").read_text()
    assert "<canvas" in html and "FUSED" in html


def test_gated_signal_baseline_ignores_filler() -> None:
    """Less talking must not make ordinary speech look like yelling (live-run bug)."""
    from buckclips.detect.fusion import robust_z

    rng = np.random.default_rng(0)
    n, window = 12_000, 1_200
    x = rng.normal(8.0, 0.5, n)
    mask = np.ones(n, dtype=bool)
    mask[6_000:] = rng.random(n - 6_000) < 0.45  # talks half as much in the second half
    floor = float(np.percentile(x[mask], 10))
    gated = np.where(mask, x, floor)
    naive = robust_z(gated, window)
    fixed = robust_z(gated, window, mask)
    # Same speech, same distribution: z-scores of speech bins shouldn't jump.
    first, second = fixed[:6_000][mask[:6_000]], fixed[6_000:][mask[6_000:]]
    assert abs(np.percentile(second, 95) - np.percentile(first, 95)) < 0.5
    assert np.percentile(naive[6_000:][mask[6_000:]], 95) > np.percentile(second, 95) + 0.5
    assert (fixed[~mask] == 0).all()


def test_a_still_talking_head_is_not_a_static_screen(cfg: DetectSettings) -> None:
    # A podcast on a dark set: nothing moves (static everywhere), someone talks
    # from 60 s to 120 s, then silence (a real BRB stretch).
    n = 400  # 200 s at 0.5 s bins
    loud = _noise(n, 3, 0.3)
    static = _series("video.static", np.ones(n), penalty=True)
    voice = _series("audio.voice", _noise(n, 4, 0.3), active=[(60.0, 120.0)])
    f = fuse({"audio.loudness": _series("audio.loudness", loud), "video.static": static,
              "audio.voice": voice}, cfg, n, HOP)  # fmt: skip
    assert f.static is not None
    talking, silent = f.static[int(70 / HOP) : int(110 / HOP)], f.static[int(150 / HOP) :]
    assert float(np.max(talking)) == 0  # speech lifts the penalty
    assert float(np.min(silent)) == 1  # a still frame with no one talking is still static
    # A few seconds around speech count too (pauses between sentences).
    assert f.static[int(62 / HOP)] == 0 and f.static[int(123 / HOP)] == 0


def test_clips_are_kept_inside_the_media() -> None:
    """The last word's 0.3 s tail ran past the end of a --to part; the render failed."""
    from buckclips.detect.candidates import within
    from buckclips.models.candidates import Candidate, ClipKind, WhyRecord

    def cand(cid: str, start: float, end: float) -> Candidate:
        return Candidate(id=cid, kind=ClipKind.SHORT, start=start, end=end, peak=start,
                         signal_score=0.5, score=0.5,
                         why=WhyRecord(peak_time=start, fused_at_peak=0.5,
                                       agreeing_signals=[]))  # fmt: skip

    kept = within([cand("a", 157.8, 180.28), cand("b", 10, 20), cand("c", 180.1, 181)], 180.0)
    assert [(c.id, c.start, c.end) for c in kept] == [("a", 157.8, 180.0), ("b", 10, 20)]
