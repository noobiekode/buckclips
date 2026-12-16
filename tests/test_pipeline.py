from pathlib import Path

import pytest

from buckclips.config import Settings, load_settings
from buckclips.models import StageStatus, TimeRange
from buckclips.pipeline import (
    PipelineError,
    ProgressEvent,
    ProgressKind,
    Stage,
    StageContext,
    Workspace,
    make_project_id,
    run_pipeline,
    write_json_atomic,
)


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(user_config=tmp_path / "none.toml", environ={}, load_dotenv_file=False)


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    return Workspace.open_or_create(tmp_path / "proj", source="test")


def _counting_stage(calls: list[str], name: str = "a", **kw: object) -> Stage:
    def run(ctx: StageContext) -> None:
        calls.append(name)
        src = ctx.workspace.path("input.txt")
        text = src.read_text() if src.exists() else ""
        write_json_atomic(ctx.workspace.path(f"{name}.json"), {"seen": text})

    return Stage(name=name, run=run, outputs=(f"{name}.json",), **kw)  # type: ignore[arg-type]


def test_second_run_is_cached(ws: Workspace, settings: Settings) -> None:
    calls: list[str] = []
    stage = _counting_stage(calls)
    events: list[ProgressEvent] = []
    run_pipeline(ws, settings, [stage])
    run_pipeline(ws, settings, [stage], progress=events.append)
    assert calls == ["a"]
    assert events[0].kind is ProgressKind.SKIPPED


def test_changed_input_reruns(ws: Workspace, settings: Settings) -> None:
    calls: list[str] = []
    stage = _counting_stage(calls, inputs=("input.txt",))
    ws.path("input.txt").write_text("one")
    run_pipeline(ws, settings, [stage])
    ws.path("input.txt").write_text("two")
    run_pipeline(ws, settings, [stage])
    assert calls == ["a", "a"]


def test_changed_relevant_config_reruns_but_irrelevant_does_not(
    ws: Workspace, settings: Settings
) -> None:
    calls: list[str] = []
    stage = _counting_stage(calls, config_sections=("render",))
    run_pipeline(ws, settings, [stage])
    settings.cost.max_usd_per_run = 9  # not a dependency of the stage
    run_pipeline(ws, settings, [stage])
    settings.render.max_fps = 30
    run_pipeline(ws, settings, [stage])
    assert calls == ["a", "a"]


def test_force_and_deleted_output_rerun(ws: Workspace, settings: Settings) -> None:
    calls: list[str] = []
    stage = _counting_stage(calls)
    run_pipeline(ws, settings, [stage])
    run_pipeline(ws, settings, [stage], force=["a"])
    ws.path("a.json").unlink()
    run_pipeline(ws, settings, [stage])
    assert calls == ["a", "a", "a"]


def test_failure_is_recorded_and_stops_later_stages(ws: Workspace, settings: Settings) -> None:
    calls: list[str] = []

    def boom(ctx: StageContext) -> None:
        ctx.warn("about to fail")
        raise ValueError("bad input")

    stages = [Stage(name="boom", run=boom), _counting_stage(calls, name="after")]
    with pytest.raises(PipelineError) as info:
        run_pipeline(ws, settings, stages)
    assert info.value.stage == "boom"
    record = ws.load_manifest().stages["boom"]
    assert record.status is StageStatus.FAILED
    assert "bad input" in (record.error or "")
    assert record.warnings == ["about to fail"]
    assert calls == []


def test_missing_declared_output_fails(ws: Workspace, settings: Settings) -> None:
    lazy = Stage(name="lazy", run=lambda ctx: None, outputs=("never.json",))
    with pytest.raises(PipelineError, match="declared outputs"):
        run_pipeline(ws, settings, [lazy])


def test_partial_status(ws: Workspace, settings: Settings) -> None:
    def partial(ctx: StageContext) -> None:
        ctx.mark_partial("budget reached")

    records = run_pipeline(ws, settings, [Stage(name="p", run=partial)])
    assert records["p"].status is StageStatus.PARTIAL


def test_a_stage_can_ask_to_run_again_next_time(ws: Workspace, settings: Settings) -> None:
    """For output that had to do without something temporary (a local model server)."""
    calls: list[str] = []
    again = True

    def run(ctx: StageContext) -> None:
        calls.append("r")
        write_json_atomic(ctx.workspace.path("r.json"), {})
        if again:
            ctx.retry_next_run()

    stage = Stage(name="r", run=run, outputs=("r.json",))
    assert run_pipeline(ws, settings, [stage])["r"].status is StageStatus.DONE
    run_pipeline(ws, settings, [stage])
    assert calls == ["r", "r"]  # not cached while it keeps asking
    again = False
    run_pipeline(ws, settings, [stage])
    run_pipeline(ws, settings, [stage])
    assert calls == ["r", "r", "r"]  # satisfied on the third run, cached after


def test_workspace_root_is_absolute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Relative workspace roots broke ``relative_to`` on yt-dlp's absolute paths."""
    monkeypatch.chdir(tmp_path)
    ws = Workspace(Path("projects/p1"))
    downloaded = (tmp_path / "projects/p1/media/ranges/s01.mp4").resolve()
    assert ws.root.is_absolute()
    assert downloaded.relative_to(ws.root) == Path("media/ranges/s01.mp4")


def test_workspace_rejects_escaping_paths(ws: Workspace) -> None:
    with pytest.raises(ValueError):
        ws.path("../outside.json")
    with pytest.raises(ValueError):
        ws.path("/etc/passwd")


def test_project_id_is_stable_and_safe() -> None:
    a = make_project_id("https://www.twitch.tv/videos/123", "Épic Boss/Fight: Part 2!")
    assert a == make_project_id("https://www.twitch.tv/videos/123", "Épic Boss/Fight: Part 2!")
    assert a.startswith("epic-boss-fight-part-2-")
    assert make_project_id("https://www.twitch.tv/videos/124", "Épic Boss/Fight: Part 2!") != a


def test_time_range_validation() -> None:
    r = TimeRange(start=10, end=25)
    assert r.duration == 15
    assert r.overlap(TimeRange(start=20, end=40)) == 5
    with pytest.raises(ValueError):
        TimeRange(start=5, end=5)
