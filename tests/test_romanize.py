from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import litellm
import pytest
from pydantic import ValidationError

import buckclips.providers.llm as llm_mod
import buckclips.render.plan as plan_mod
import buckclips.render.romanize as romanize_mod
from buckclips.config import Settings, load_settings
from buckclips.models import (
    CaptionPlan,
    EditPlan,
    MediaFiles,
    MediaInfo,
    PlanIndex,
    Segment,
    Transcript,
    VideoStream,
    Word,
)
from buckclips.models.candidates import Candidate, ClipKind, Selection, WhyRecord
from buckclips.pipeline import Workspace, read_model, run_pipeline, write_model
from buckclips.render import PLAN
from buckclips.render.romanize import indic_share, romanize_word


@pytest.mark.parametrize(
    ("devanagari", "hinglish"),
    [("भाई", "bhai"), ("क्या", "kya"), ("ये", "ye"), ("गया", "gaya"), ("नहीं", "nahin"),
     ("कमरा", "kamra"), ("करना", "karna"), ("समझ", "samajh"), ("है", "hai"), ("मैं", "main"),
     ("मज़ा", "maza"), ("फ़ोन", "fon"), ("प्यार", "pyar"), ("ठीक।", "thik."),
     ("दोस्त,", "dost,"), ("१२३", "123"), ("game", "game")],
)  # fmt: skip
def test_rule_based_romanization_reads_like_hinglish(devanagari: str, hinglish: str) -> None:
    assert romanize_word(devanagari) == hinglish


def test_indic_share() -> None:
    words = [Word(start=0, end=1, text=t) for t in (" भाई", " what", " क्या")]
    assert indic_share(words) == pytest.approx(7 / 11)  # भाई=3, क्या=4, what=4
    assert indic_share([Word(start=0, end=1, text=" hello")]) == 0


def test_caption_display_must_match_words() -> None:
    words = [Word(start=0, end=1, text=" भाई"), Word(start=1, end=2, text=" क्या")]
    with pytest.raises(ValidationError):
        CaptionPlan(words=words, display=["bhai"])
    cp = CaptionPlan(words=words, display=["bhai", "kya"], display_source="rules")
    assert [w.text for w in cp.shown_words()] == ["bhai", "kya"]
    assert cp.shown_words()[1].start == 1  # timing untouched


# --- plan stage ------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return load_settings(
        overrides={"paths": {"workspace_root": str(tmp_path / "p")},
                   "render": {"short_crop": "center"}},
        user_config=tmp_path / "x", environ={}, load_dotenv_file=False,
    )  # fmt: skip


HINDI = ["भाई", "ये", "क्या", "हो", "गया", "सब्सक्राइब"]


def _project(tmp_path: Path) -> Workspace:
    ws = Workspace.open_or_create(tmp_path / "proj")
    words = [
        Word(start=10 + i * 0.5, end=10.4 + i * 0.5, text=f" {t}") for i, t in enumerate(HINDI)
    ]
    write_model(ws.path("transcript.json"), Transcript.new(
        backend="none", model="none", duration=60, language="hi",
        segments=[Segment(start=10, end=13, text=" ".join(HINDI), words=words)]))  # fmt: skip
    video = VideoStream(index=0, codec="h264", width=1920, height=1080, fps=30)
    info = MediaInfo(path="x.mp4", duration=60, format_name="mp4", video=video)
    write_model(ws.path("media.json"), MediaFiles.new(audio="media/audio.wav",
                render_source="x.mp4", source_media=info))  # fmt: skip
    why = WhyRecord(peak_time=11, fused_at_peak=1, agreeing_signals=[])
    cand = Candidate(id="s01", kind=ClipKind.SHORT, start=8, end=20, peak=11, signal_score=1,
                     score=1, why=why)  # fmt: skip
    write_model(ws.path("selection.json"), Selection.new(short=[cand]))
    return ws


def _plan(ws: Workspace) -> EditPlan:
    index = read_model(ws.path("plans/index.json"), PlanIndex)
    return read_model(ws.path(index.plans[0].path), EditPlan)


def test_plan_romanizes_with_rules_without_a_key(tmp_path: Path, settings: Settings) -> None:
    ws = _project(tmp_path)
    run_pipeline(ws, settings, [PLAN])
    cap = _plan(ws).captions
    assert cap is not None and cap.display_source == "rules"
    assert cap.display == ["bhai", "ye", "kya", "ho", "gaya", "sabskraib"]
    assert [w.text.strip() for w in cap.words] == HINDI  # original words kept


def test_plan_keeps_native_script_when_asked(tmp_path: Path, settings: Settings) -> None:
    settings.captions.script = "native"
    ws = _project(tmp_path)
    run_pipeline(ws, settings, [PLAN])
    cap = _plan(ws).captions
    assert cap is not None and cap.display is None


def test_plan_romanizes_with_the_package_model(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm_mod, "provider_ready", lambda model, *_: (True, []))
    monkeypatch.setattr(plan_mod, "provider_ready", lambda model, *_: (True, []))
    replies = [
        ["bhai", "ye", "kya"],  # wrong count: must be repaired, not accepted
        ["bhai", "ye", "kya", "ho", "gaya", "subscribe"],
    ]
    calls: list[dict[str, Any]] = []

    def completion(**kwargs: Any) -> Any:
        calls.append(kwargs)
        text = json.dumps({"words": replies[min(len(calls) - 1, 1)]})
        return litellm.ModelResponse(
            choices=[{"message": {"role": "assistant", "content": text},
                      "finish_reason": "stop"}],
            usage={"prompt_tokens": 300, "completion_tokens": 40, "total_tokens": 340},
        )  # fmt: skip

    monkeypatch.setattr(litellm, "completion", completion)
    ws = _project(tmp_path)
    run_pipeline(ws, settings, [PLAN])
    cap = _plan(ws).captions
    assert cap is not None and cap.display_source == "llm"
    assert cap.display == ["bhai", "ye", "kya", "ho", "gaya", "subscribe"]
    assert len(calls) == 2 and calls[0]["model"] == settings.models.package
    log = ws.path("llm_calls.jsonl").read_text()
    assert '"role": "package"' in log and "भाई" not in log  # no content in the log


def test_one_bad_reply_only_affects_that_clip(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A truncated reply used to switch the whole run to rules (live GTA run)."""
    monkeypatch.setattr(llm_mod, "provider_ready", lambda model, *_: (True, []))
    monkeypatch.setattr(plan_mod, "provider_ready", lambda model, *_: (True, []))
    ws = _project(tmp_path)
    sel = read_model(ws.path("selection.json"), Selection)
    second = sel.short[0].model_copy(update={"id": "s02"})
    write_model(ws.path("selection.json"), Selection.new(short=[sel.short[0], second]))
    calls: list[dict[str, Any]] = []

    def completion(**kwargs: Any) -> Any:
        calls.append(kwargs)
        first_clip = len(calls) == 1  # truncation is not retried, so one call
        text = '{"words": ["bhai", "ye' if first_clip else json.dumps(
            {"words": ["bhai", "ye", "kya", "ho", "gaya", "subscribe"]})  # fmt: skip
        return litellm.ModelResponse(
            choices=[{"message": {"role": "assistant", "content": text},
                      "finish_reason": "length" if first_clip else "stop"}],
            usage={"prompt_tokens": 300, "completion_tokens": 40, "total_tokens": 340},
        )  # fmt: skip

    monkeypatch.setattr(litellm, "completion", completion)
    run_pipeline(ws, settings, [PLAN])
    sources = {e.id: read_model(ws.path(e.path), EditPlan).captions.display_source  # type: ignore[union-attr]
               for e in read_model(ws.path("plans/index.json"), PlanIndex).plans}  # fmt: skip
    assert sources == {"s01": "rules", "s02": "llm"}
    assert calls[-1]["max_tokens"] >= 256 + 6 * 28


def test_long_clips_are_romanized_in_batches(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A miscounted batch falls back alone; other batches keep the model's text."""
    monkeypatch.setattr(llm_mod, "provider_ready", lambda model, *_: (True, []))
    monkeypatch.setattr(plan_mod, "provider_ready", lambda model, *_: (True, []))
    monkeypatch.setattr(romanize_mod, "BATCH", 4)
    calls: list[int] = []

    def completion(**kwargs: Any) -> Any:
        n = int(re.findall(r"exactly (\d+) strings", kwargs["messages"][1]["content"])[0])
        calls.append(n)
        # The 4-word batch is always miscounted (its call and both repairs).
        words = ["x"] * (n - 1 if n == 4 else n)
        return litellm.ModelResponse(
            choices=[{"message": {"role": "assistant", "content": json.dumps({"words": words})},
                      "finish_reason": "stop"}],
            usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        )  # fmt: skip

    monkeypatch.setattr(litellm, "completion", completion)
    ws = _project(tmp_path)  # 6 words -> batches of 4 and 2
    run_pipeline(ws, settings, [PLAN])
    cap = _plan(ws).captions
    assert cap is not None and cap.display_source == "mixed"
    assert cap.display == ["bhai", "ye", "kya", "ho", "x", "x"]  # rules, then the model
    assert calls == [4, 4, 4, 2]  # one call + two repairs for the bad batch
