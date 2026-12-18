"""LLM wrapper, cost control and the detect.rank stage, with LiteLLM stubbed out."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import litellm
import pytest
from pydantic import BaseModel

from buckclips.config import Settings, load_settings
from buckclips.detect import DETECT_RANK, estimate_cost
from buckclips.media import find_tools, probe_media, run_ffmpeg
from buckclips.models import MediaFiles, Segment, SourceInfo, SourceKind, Transcript
from buckclips.models.candidates import (
    Candidate,
    Candidates,
    ClipKind,
    Selection,
    SignalContribution,
    WhyRecord,
)
from buckclips.pipeline import Workspace, read_model, run_pipeline, write_model
from buckclips.providers import (
    LLM,
    BudgetExceededError,
    CostMeter,
    InvalidOutputError,
    ProviderRefusalError,
    ProviderUnavailableError,
    extract_json,
)
from buckclips.providers import llm as llm_mod

# --- helpers -------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)


def _response(text: str, finish: str = "stop", tokens: tuple[int, int] = (1000, 200)) -> Any:
    return litellm.ModelResponse(
        choices=[{"message": {"role": "assistant", "content": text}, "finish_reason": finish}],
        usage={
            "prompt_tokens": tokens[0],
            "completion_tokens": tokens[1],
            "total_tokens": sum(tokens),
        },
    )


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_mod, "provider_ready", lambda model, *_: (True, []))
    import buckclips.detect.rank as rank_mod

    monkeypatch.setattr(rank_mod, "provider_ready", lambda model, *_: (True, []))


def _stub(monkeypatch: pytest.MonkeyPatch, fn: Callable[..., Any]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def completion(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return fn(**kwargs)

    monkeypatch.setattr(litellm, "completion", completion)
    return calls


class Echo(BaseModel):
    value: int


# --- JSON extraction & LLM wrapper ------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        '{"value": 3}',
        'Sure! Here it is:\n```json\n{"value": 3}\n```',
        '<think>hmm {"value": 9}</think>{"value": 3} trailing',
    ],
)
def test_extract_json(text: str) -> None:
    assert extract_json(text) == {"value": 3}


def test_repair_loop_recovers(
    settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = iter(['{"value": "not a number"}', '{"value": 4}'])
    calls = _stub(monkeypatch, lambda **kw: _response(next(replies)))
    meter = CostMeter(settings)
    out = LLM(settings, meter).complete_json("bulk", stage="t", system="s", user="u", schema=Echo)
    assert out.value == 4
    assert [r.status for r in meter.records] == ["invalid_output", "ok"]
    # the repair message names the problem but never echoes the bad output back
    repair = calls[1]["messages"][-1]["content"]
    assert "not valid" in repair and "not a number" not in repair.split("Problem:")[0]
    assert "temperature" not in calls[0]


def test_truncated_output_is_not_retried(
    settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _stub(monkeypatch, lambda **kw: _response('{"val', finish="length"))
    with pytest.raises(InvalidOutputError, match="max_tokens"):
        LLM(settings, CostMeter(settings)).complete_json(
            "bulk", stage="t", system="s", user="u", schema=Echo
        )
    assert len(calls) == 1


def test_refusal_raises(settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _stub(monkeypatch, lambda **kw: _response("", finish="content_filter"))
    with pytest.raises(ProviderRefusalError):
        LLM(settings, CostMeter(settings)).complete_json(
            "bulk", stage="t", system="s", user="u", schema=Echo
        )


def test_missing_key(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_mod, "provider_ready", lambda m, *_: (False, ["ANTHROPIC_API_KEY"]))
    with pytest.raises(ProviderUnavailableError, match="ANTHROPIC_API_KEY"):
        LLM(settings, CostMeter(settings)).complete_json(
            "bulk", stage="t", system="s", user="u", schema=Echo
        )


# --- cost meter -----------------------------------------------------------------


def test_cost_uses_config_prices_and_tiers(settings: Settings) -> None:
    meter = CostMeter(settings)
    haiku = settings.models.bulk
    assert meter.cost(haiku, 50_000, 0) == pytest.approx(0.005)  # 50k × $0.10/M
    # prompts above the 100k threshold are billed at the higher tier rate
    assert meter.cost(haiku, 200_000, 0) == pytest.approx(0.10)  # 200k × $0.50/M
    assert meter.cost("someprovider/unknown-model", 1_000_000, 0) == pytest.approx(
        settings.cost.unpriced_input_per_mtok
    )
    assert "someprovider/unknown-model" in meter.unpriced_models


def test_budget_blocks_call_before_it_happens(
    settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.cost.max_usd_per_run = 0.0001
    calls = _stub(monkeypatch, lambda **kw: _response('{"value": 1}'))
    meter = CostMeter(settings, settings.paths.workspace_root / "log.jsonl")
    with pytest.raises(BudgetExceededError):
        LLM(settings, meter).complete_json(
            "rank", stage="t", system="s", user="u", schema=Echo, max_tokens=4096
        )
    assert calls == []
    assert meter.records[0].status == "skipped_budget"


# --- detect.rank stage ------------------------------------------------------------


def _cand(cid: str, start: float, signal: float) -> Candidate:
    return Candidate(
        id=cid,
        kind=ClipKind.SHORT,
        start=start,
        end=start + 20,
        peak=start + 10,
        signal_score=signal,
        score=signal,
        categories=["hype"],
        why=WhyRecord(
            peak_time=start + 10,
            fused_at_peak=signal,
            agreeing_signals=["audio.loudness"],
            contributions={
                "audio.loudness": SignalContribution(
                    raw=-12, unit="dBFS", z=4.2, strength=0.7, weight=1, share=1
                )
            },
        ),
    )


@pytest.fixture
def ranked_ws(tmp_path: Path, settings: Settings) -> Workspace:
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    ws = Workspace.open_or_create(tmp_path / "p")
    ws.path("media").mkdir()
    run_ffmpeg(
        find_tools(),
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=10:d=200",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(ws.path("media/proxy.mp4")),
        ],
    )
    write_model(
        ws.path("media.json"),
        MediaFiles.new(
            audio="media/audio.wav",
            proxy="media/proxy.mp4",
            proxy_media=probe_media(find_tools(), ws.path("media/proxy.mp4")),
        ),
    )
    write_model(
        ws.path("source.json"),
        SourceInfo.new(
            kind=SourceKind.LOCAL,
            input="x",
            platform="local",
            title="Ranked night",
            duration=200,
            download_mode="local",
        ),
    )
    segs = [Segment(start=t, end=t + 3, text=f" line at {t}") for t in range(0, 200, 5)]
    write_model(
        ws.path("transcript.json"),
        Transcript.new(language="en", backend="x", model="x", duration=200, segments=segs),
    )
    cands = [_cand(f"s{i:02d}", 10 + i * 30, 0.9 - i * 0.1) for i in range(1, 6)]
    write_model(ws.path("candidates.json"), Candidates.new(short=cands))
    settings.detect.short.count = 2
    settings.detect.long.count = 0
    return ws


def _fake_llm(**kw: Any) -> Any:
    system = kw["messages"][0]["content"]
    user = kw["messages"][1]["content"]
    text = user if isinstance(user, str) else user[0]["text"]
    ids = re.findall(r"Candidate (s\d+)", text)
    if "Score EVERY" in text:
        # the LLM disagrees with signals: s05 (weakest by signal) is the best moment
        return _response(
            json.dumps(
                {
                    "items": [
                        {
                            "id": i,
                            "score": 95 if i == "s05" else 40,
                            "category": "clutch",
                            "keep": i != "s03",
                            "reason": "r",
                        }
                        for i in [*ids, "s99"]
                    ]
                }
            )
        )
    if "AGAINST EACH OTHER" in text:
        return _response(
            json.dumps(
                {
                    "ranking": [
                        {
                            "id": i,
                            "score": 97 if i == "s05" else 30,
                            "hook": "One HP clutch",
                            "start_line": None,
                            "end_line": None,
                        }
                        for i in ids
                    ]
                }
            )
        )
    assert "grid of 8 frames" in text and kw["messages"][1]["content"][1]["type"] == "image_url"
    assert "JSON Schema" in system
    # s01 (clip 40-60 s) shows a lobby: its first tile is at 0:41
    scene = "menu_loading_or_lobby" if "tile 1 = 0:41" in text else "gameplay_action"
    return _response(json.dumps({"scene": scene, "notable": "yes", "action_starts_at_tile": None}))


def test_rank_stage_with_llm_and_vision(
    ranked_ws: Workspace, settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _stub(monkeypatch, _fake_llm)
    run_pipeline(ranked_ws, settings, [DETECT_RANK])
    sel = read_model(ranked_ws.path("selection.json"), Selection)
    assert sel.llm_used and sel.vision_used
    # LLM + vision lifted the signal-weakest moment; vision rejected the lobby (s01)
    assert [c.id for c in sel.short] == ["s05", "s02"], [(c.id, c.score) for c in sel.short]
    assert all(c.id != "s03" for c in sel.short)  # keep=false is respected
    assert sel.short[0].why.llm and sel.short[0].why.llm["hook"] == "One HP clutch"
    assert sel.short[0].why.vision and sel.short[0].why.vision["scene"] == "gameplay_action"
    assert sel.cost_usd > 0
    assert ranked_ws.path("llm_calls.jsonl").exists()
    assert {c["model"] for c in calls} >= {settings.models.bulk, settings.models.rank}


def test_a_vision_tile_past_the_grid_is_ignored(
    ranked_ws: Workspace, settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(**kw: Any) -> Any:
        user = kw["messages"][1]["content"]
        text = user if isinstance(user, str) else user[0]["text"]
        if "grid of 8 frames" in text:
            # Small local models sometimes count past the grid (seen with gemma3:4b).
            return _response(json.dumps({"scene": "gameplay_action", "notable": "yes",
                                         "action_starts_at_tile": 12}))  # fmt: skip
        return _fake_llm(**kw)

    _stub(monkeypatch, fake)
    run_pipeline(ranked_ws, settings, [DETECT_RANK])
    sel = read_model(ranked_ws.path("selection.json"), Selection)
    assert sel.vision_used and len(sel.short) == 2


def test_rank_stage_without_key_falls_back_to_signals(
    ranked_ws: Workspace, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import buckclips.detect.rank as rank_mod

    monkeypatch.setattr(llm_mod, "provider_ready", lambda m, *_: (False, ["ANTHROPIC_API_KEY"]))
    monkeypatch.setattr(rank_mod, "provider_ready", lambda m, *_: (False, ["ANTHROPIC_API_KEY"]))
    run_pipeline(ranked_ws, settings, [DETECT_RANK])
    sel = read_model(ranked_ws.path("selection.json"), Selection)
    assert not sel.llm_used
    assert [c.id for c in sel.short] == ["s01", "s02"]  # pure signal order
    assert any("ANTHROPIC_API_KEY" in n for n in sel.notes)


def test_rank_stage_budget_hit_is_partial(
    ranked_ws: Workspace, settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub(monkeypatch, _fake_llm)
    settings.cost.max_usd_per_run = 0.002  # enough for bulk scoring, not for the rerank
    records = run_pipeline(ranked_ws, settings, [DETECT_RANK])
    sel = read_model(ranked_ws.path("selection.json"), Selection)
    assert records["detect.rank"].status.value == "partial"
    assert sel.partial_reason and "budget" in sel.partial_reason
    assert len(sel.short) == 2  # still delivers clips


def test_estimate_cost(ranked_ws: Workspace, settings: Settings, keys: None) -> None:
    est = estimate_cost(ranked_ws.root, settings)
    assert est["ready"] and est["total_usd"] > 0
    assert set(est["by_role"]) == {"bulk", "rank", "vision"}


def test_rank_stage_never_writes_api_key(
    ranked_ws: Workspace, settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = "sk-ant-api03-LEAKleakLEAKleak0123456789abcdef"
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)

    def leaky(**_: Any) -> Any:
        raise litellm.AuthenticationError(  # type: ignore[attr-defined]
            message=f"invalid x-api-key {key}", llm_provider="anthropic", model="m"
        )

    _stub(monkeypatch, leaky)
    run_pipeline(ranked_ws, settings, [DETECT_RANK])
    files = [p for p in ranked_ws.root.rglob("*") if p.is_file()]
    assert ranked_ws.path("llm_calls.jsonl") in files
    for path in files:
        assert key.encode() not in path.read_bytes(), path


def test_stream_header_says_what_is_missing() -> None:
    from buckclips.detect.prompts import stream_header

    text = stream_header(
        "GTA VI", "hi", {"audio.voice": True, "chat.velocity": False, "transcript.cues": True}
    )
    assert "NOT available for this video: video (motion, scene cuts), chat replay" in text
    assert "Never mention" in text and "Transcript language: hi" in text
    assert "NOT available" not in stream_header(
        "x",
        None,
        {
            "chat.hype": True,
            "audio.onset": True,
            "video.motion": True,
            "transcript.cues": True,
            "external.heatmap": True,
        },
    )


def test_litellm_never_loads_dotenv_on_its_own() -> None:
    """Importing LiteLLM must not load a .env by itself.

    In its default mode it searched upward from its own install directory, found the
    checkout's .env, and so "no key" runs and tests made real, paid calls.
    """
    import os
    import subprocess
    import sys

    code = (
        "import dotenv\n"
        "calls = []\n"
        "dotenv.load_dotenv = lambda *a, **k: calls.append(1)\n"
        "import buckclips, litellm\n"
        "print(len(calls))\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "LITELLM_MODE"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                         text=True, check=True)  # fmt: skip
    assert out.stdout.strip().splitlines()[-1] == "0"


def test_an_empty_key_is_not_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """.env.example's `ANTHROPIC_API_KEY=` made keyless runs attempt (failing) calls."""
    import os

    from buckclips.providers import provider_ready

    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    ok, missing = provider_ready("anthropic/claude-haiku-5-5")
    assert not ok and "ANTHROPIC_API_KEY" in missing
    assert os.environ["ANTHROPIC_API_KEY"] == ""  # the environment is left as it was
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    assert provider_ready("anthropic/claude-haiku-5-5")[0]


def test_litellm_retry_dependency_is_installed() -> None:
    """LiteLLM imports tenacity only when retrying, and doesn't declare it."""
    import importlib.util

    assert importlib.util.find_spec("tenacity") is not None


# --- detect.find: a moment the user describes (ADR 0038) ------------------------------


def _with_signals_and_a_dragon(ws: Workspace) -> None:
    """Signals for re-fusing, and a transcript line the AI can find."""
    from buckclips.models.signals import SignalIndex, SignalSeries

    ws.path("signals").mkdir(exist_ok=True)
    index = SignalIndex.new(hop_s=0.5, duration=200, signals={"audio.loudness": True})
    write_model(ws.path("signals/index.json"), index)
    write_model(
        ws.path("signals/audio.loudness.json"),
        SignalSeries.new(
            name="audio.loudness",
            available=True,
            hop_s=0.5,
            values=[5.0 + (i % 7) * 0.1 for i in range(400)],
        ),
    )
    t = read_model(ws.path("transcript.json"), Transcript)
    segs = [s for s in t.segments if not 168 <= s.start <= 178]
    segs.append(Segment(start=170, end=174, text=" and then the dragon breathed fire on me"))
    segs.sort(key=lambda s: s.start)
    write_model(ws.path("transcript.json"), t.model_copy(update={"segments": segs}))


def _find_llm(**kw: Any) -> Any:
    user = kw["messages"][1]["content"]
    text = user if isinstance(user, str) else user[0]["text"]
    if "one line per id" in text:
        assert '"the dragon fight"' in text
        line = re.search(r"(L\d+) \[[\d:]+\] and then the dragon", text)
        assert line is not None
        return _response(json.dumps({"moments": [
            {"start_line": line.group(1), "end_line": line.group(1), "relevance": 90,
             "reason": "the dragon attacks"},
            {"start_line": "L999", "end_line": "L999", "relevance": 99, "reason": "invented"},
        ]}))  # fmt: skip
    if "Score EVERY" in text:
        assert "match from 0 to 100" in text
        cards = re.split(r"(?=Candidate [sa]\d+)", text)
        items = []
        for card in cards:
            m = re.match(r"Candidate ([sa]\d+)", card)
            if m:
                items.append({"id": m.group(1), "score": 60, "category": "clutch", "keep": True,
                              "match": 95 if "dragon" in card else 5})  # fmt: skip
        return _response(json.dumps({"items": items}))
    if "AGAINST EACH OTHER" in text:
        assert 'asked for: "the dragon fight"' in text
        ids = re.findall(r"Candidate ([sa]\d+)", text)
        return _response(json.dumps({"ranking": [{"id": i, "score": 60} for i in ids]}))
    return _response(json.dumps({"scene": "gameplay_action", "notable": "yes"}))


def test_find_adds_the_moment_the_ai_found_and_ranks_it_first(
    ranked_ws: Workspace, settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_signals_and_a_dragon(ranked_ws)
    _stub(monkeypatch, _find_llm)
    settings.detect.find = "the dragon fight"
    run_pipeline(ranked_ws, settings, [DETECT_RANK])
    sel = read_model(ranked_ws.path("selection.json"), Selection)
    first = sel.short[0]
    # s05 (160-180 s, last by signal) already shows the line the AI found at 170 s: it
    # is tagged with the find instead of a duplicate clip being made, and ranks first.
    assert first.id == "s05" and first.start <= 170 <= first.end, [c.id for c in sel.short]
    assert first.why.find and first.why.find["source"] == "ai"
    assert not any(c.id.startswith("a") for c in sel.short)
    assert first.why.llm and first.why.llm["match"] == 95
    assert any("found" in n and "dragon" in n for n in sel.notes)
    assert any("1 of the shorts show it" in n for n in sel.notes)


def test_find_makes_a_clip_where_no_candidate_shows_the_moment(
    ranked_ws: Workspace, settings: Settings, keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_signals_and_a_dragon(ranked_ws)
    cands = read_model(ranked_ws.path("candidates.json"), Candidates)
    cands.short = [c for c in cands.short if c.id != "s05"]  # nothing covers 170 s now
    write_model(ranked_ws.path("candidates.json"), cands)
    _stub(monkeypatch, _find_llm)
    settings.detect.find = "the dragon fight"
    run_pipeline(ranked_ws, settings, [DETECT_RANK])
    sel = read_model(ranked_ws.path("selection.json"), Selection)
    first = sel.short[0]
    assert first.id == "a01" and first.start <= 170 <= first.end, [c.id for c in sel.short]
    assert first.why.find and first.why.find["source"] == "ai"
    # It quotes what was said, and keeps the model's reason apart.
    assert "dragon breathed fire" in str(first.why.find["text"])
    assert first.why.find["reason"] == "the dragon attacks"
    assert first.why.contributions  # a real candidate, explained by the signals too


def test_find_without_a_key_ranks_word_matches_first(
    ranked_ws: Workspace, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import buckclips.detect.rank as rank_mod

    monkeypatch.setattr(llm_mod, "provider_ready", lambda m, *_: (False, ["ANTHROPIC_API_KEY"]))
    monkeypatch.setattr(rank_mod, "provider_ready", lambda m, *_: (False, ["ANTHROPIC_API_KEY"]))
    cands = read_model(ranked_ws.path("candidates.json"), Candidates)
    weakest = cands.short[-1]  # s05: last by signal
    weakest.why.find = {"match": 0.8, "source": "text", "text": "the dragon"}
    write_model(ranked_ws.path("candidates.json"), cands)
    settings.detect.find = "the dragon"
    run_pipeline(ranked_ws, settings, [DETECT_RANK])
    sel = read_model(ranked_ws.path("selection.json"), Selection)
    assert [c.id for c in sel.short] == ["s05", "s01"]


def test_estimate_counts_the_find_search(
    ranked_ws: Workspace, settings: Settings, keys: None
) -> None:
    plain = estimate_cost(ranked_ws.root, settings)["by_role"]["bulk"]
    settings.detect.find = "the dragon"
    assert estimate_cost(ranked_ws.root, settings)["by_role"]["bulk"] > plain
