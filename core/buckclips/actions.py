"""What a front-end can ask for, as plain functions (AGENTS.md rule 2).

The CLI and the local server both turn a user's request into one of these calls, so
the order of stages, the LLM cost check and the run summary live in one place:

- :func:`run_source`: run the pipeline on a URL or local file.
- :func:`rerender`: re-render a project's clips after its edit plans changed.
- :func:`best_of`: rank a finished live session and render its best clips.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_args

from buckclips.config import SafeZoneName, Settings
from buckclips.models import LiveClip, StageRecord
from buckclips.pipeline import (
    ProgressCallback,
    ProgressEvent,
    ProgressKind,
    Stage,
    Workspace,
    run_pipeline,
)
from buckclips.pipeline.events import ignore_progress
from buckclips.providers import CostMeter

#: Called with the cost estimate (see :func:`buckclips.detect.estimate_cost`) before
#: any LLM spending; return False to rank by signals only for this run.
ApproveCost = Callable[[dict[str, Any]], bool]


@dataclass
class RunResult:
    """What :func:`run_source` did."""

    workspace: Workspace
    records: dict[str, StageRecord] = field(default_factory=dict)
    meter: CostMeter | None = None
    llm_declined: bool = False


#: Short-clip length choices offered by the front-ends: (min_s, max_s).
CLIP_LENGTHS: dict[str, tuple[float, float]] = {
    "short": (12.0, 35.0),
    "medium": (25.0, 60.0),
    "long": (45.0, 90.0),
}


def detect_presets() -> list[str]:
    """Names of the built-in detection weight presets (``detect.preset``)."""
    from importlib import resources

    folder = resources.files("buckclips.detect").joinpath("presets")
    return sorted(p.name.removesuffix(".toml") for p in folder.iterdir()
                  if p.name.endswith(".toml"))  # fmt: skip


def preset_weights() -> dict[str, dict[str, float]]:
    """Signal weights of every built-in detection preset: ``{preset: {signal: weight}}``.

    Front-ends show these so people can see what a stream type listens for.
    """
    import tomllib
    from importlib import resources

    folder = resources.files("buckclips.detect").joinpath("presets")
    out: dict[str, dict[str, float]] = {}
    for name in detect_presets():
        data = tomllib.loads(folder.joinpath(f"{name}.toml").read_text(encoding="utf-8"))
        out[name] = {str(k): float(v) for k, v in data.get("weights", {}).items()}
    return out


def run_overrides(
    *,
    max_cost: float | None = None,
    language: str | None = None,
    max_height: int | None = None,
    preset: str | None = None,
    clip_length: str | None = None,
    long_cuts: bool | None = None,
    caption_style: str | None = None,
    safe_zone: str | None = None,
    find: str | None = None,
    from_time: str | float | None = None,
    to_time: str | float | None = None,
) -> dict[str, Any]:
    """Settings overrides for the common ``run`` options (CLI flags, API fields).

    Raises:
        ValueError: An unknown preset or clip length, a description over 300 characters,
            or a part of the video that isn't a time range.
    """
    overrides: dict[str, Any] = {}
    part = clip_part(from_time, to_time)
    detect: dict[str, Any] = {}
    if find is not None and find.strip():
        if len(find.strip()) > 300:
            raise ValueError("describe the moment in at most 300 characters")
        detect["find"] = " ".join(find.split())
    if preset:
        if preset not in detect_presets():
            raise ValueError(f"unknown preset {preset!r}; choose from {detect_presets()}")
        detect["preset"] = preset
    if clip_length and clip_length != "auto":
        if clip_length not in CLIP_LENGTHS:
            raise ValueError(f"clip length must be one of {sorted(CLIP_LENGTHS)} or auto")
        lo, hi = CLIP_LENGTHS[clip_length]
        detect["short"] = {"min_s": lo, "max_s": hi}
    if long_cuts is False:
        detect["long"] = {"count": 0}
    if detect:
        overrides["detect"] = detect
    captions: dict[str, Any] = {}
    if caption_style == "none":
        captions["enabled"] = False
    elif caption_style:
        captions["style"] = caption_style
    if safe_zone:
        if safe_zone not in get_args(SafeZoneName):
            raise ValueError(f"safe zone must be one of {', '.join(get_args(SafeZoneName))}")
        captions["safe_zone"] = safe_zone
    if captions:
        overrides["captions"] = captions
    if max_cost is not None:
        overrides["cost"] = {"max_usd_per_run": max_cost}
    if language:
        overrides["transcribe"] = {"language": language.strip().lower()}
    ingest: dict[str, Any] = {}
    if max_height is not None:
        ingest["max_height"] = max_height
        overrides["render"] = {"max_height": max_height}
    if part is not None:
        ingest["from_s"], ingest["to_s"] = part[0], part[1] or 0.0
    if ingest:
        overrides["ingest"] = ingest
    return overrides


def clip_part(
    from_time: str | float | None, to_time: str | float | None
) -> tuple[float, float | None] | None:
    """The part of a video to clip, from ``--from``/``--to`` style values (None = all).

    Times are seconds or clock times (``1:20:00``, ``80:00``, ``1h20m``).

    Raises:
        ValueError: Not a time, or the end isn't after the start.
    """
    from buckclips.ingest.clip_range import MIN_PART_S, clock, parse_time

    def seconds(v: str | float | None, name: str) -> float | None:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        try:
            t = float(v) if isinstance(v, int | float) else parse_time(v)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
        if t < 0:
            raise ValueError(f"{name} can't be negative")
        return t

    a = seconds(from_time, "from") or 0.0
    b = seconds(to_time, "to")
    if b is not None and b - a < MIN_PART_S:
        raise ValueError(
            f"the part to clip ({clock(a)} to {clock(b)}) must be at least "
            f"{MIN_PART_S:.0f} seconds long"
        )
    if a <= 0 and b is None:
        return None
    return a, b


def open_source(
    source: str,
    settings: Settings,
    *,
    chat_file: Path | None = None,
    facecam: str | None = None,
) -> Workspace:
    """Open (or create) the project for ``source`` and apply a facecam override.

    Raises:
        ValueError: ``facecam`` can't be parsed.
    """
    from buckclips.layout import set_facecam_override
    from buckclips.project import open_project

    ws = open_project(source, settings, chat_file=chat_file)
    set_facecam_override(ws.root, facecam)
    return ws


def run_source(
    ws: Workspace,
    settings: Settings,
    stages: tuple[Stage, ...],
    *,
    force: bool = False,
    progress: ProgressCallback = ignore_progress,
    approve_cost: ApproveCost | None = None,
    before_rank: Callable[[], None] | None = None,
) -> RunResult:
    """Run ``stages`` on a project, asking about LLM cost before ranking.

    The stages before ``detect.rank`` run first; then, when ranking is enabled and a
    key is present, ``approve_cost`` sees the estimate. Declining disables LLM ranking
    for this run (clips are still ranked by signals). One cost meter spans the run, and
    ``run_summary.json`` is written at the end.

    Args:
        ws: The project (from :func:`open_source`).
        settings: Effective settings. ``detect.rank.enabled`` may be switched off.
        stages: Ordered stages (e.g. ``stages_until(None)``).
        force: Re-run every stage even when cached.
        progress: Progress callback.
        approve_cost: Asked before LLM spending; None approves (the cap still applies).
        before_rank: Called just before asking, e.g. to close a progress display.

    Returns:
        The records of every stage considered, and the cost meter.

    Raises:
        PipelineError: A stage failed (stages after it are not run).
    """
    from buckclips.detect import estimate_cost
    from buckclips.project import write_run_summary

    meter = CostMeter(settings, ws.path("llm_calls.jsonl"))
    resources: dict[str, Any] = {"cost_meter": meter}
    result = RunResult(workspace=ws, meter=meter)
    names = [s.name for s in stages]
    split = names.index("detect.rank") if "detect.rank" in names else len(stages)

    def run(part: tuple[Stage, ...]) -> None:
        result.records |= run_pipeline(
            ws,
            settings,
            part,
            force=[s.name for s in part] if force else (),
            progress=progress,
            resources=resources,
        )

    try:
        run(stages[:split])
        if split < len(stages):
            if before_rank is not None:
                before_rank()
            est = estimate_cost(ws.root, settings)
            if est["enabled"] and not est["ready"]:
                progress(
                    ProgressEvent(
                        stage="detect.rank",
                        kind=ProgressKind.WARNING,
                        message="no API key for the LLM models: clips are ranked by signals "
                        "only. Add a key to .env for better picks (see .env.example).",
                    )
                )
            if (
                est["enabled"]
                and est["ready"]
                and approve_cost is not None
                and not approve_cost(est)
            ):
                settings.detect.rank.enabled = False
                result.llm_declined = True
            run(stages[split:])
    finally:
        if result.records:
            write_run_summary(ws, result.records, meter)
    return result


def rerender(
    ws: Workspace,
    settings: Settings,
    *,
    force: bool = False,
    facecam: str | None = None,
    progress: ProgressCallback = ignore_progress,
) -> dict[str, StageRecord]:
    """Render a project's clips again from its edit plans.

    Only clips whose plan changed are rendered (``force`` renders all). Packaging
    runs after, so titles and thumbnails follow the new clips. A new ``facecam``
    makes the plans again (replacing hand edits to the plans it affects).

    Raises:
        ValueError: Not a project with edit plans, or ``facecam`` can't be parsed.
        PipelineError: A stage failed.
    """
    from buckclips.ingest.ranges import RANGES
    from buckclips.layout import LAYOUT, set_facecam_override
    from buckclips.package import PACKAGE
    from buckclips.render import PLAN, RENDER

    if not ws.manifest_path.exists() or not ws.path("plans/index.json").exists():
        raise ValueError(f"{ws.root} is not a project with edit plans; run it first")
    if force:
        ws.path("clips/index.json").unlink(missing_ok=True)  # forget render keys
    stages: tuple[Stage, ...] = (RANGES, RENDER, PACKAGE)
    if facecam is not None:
        set_facecam_override(ws.root, facecam)
        stages = (LAYOUT, PLAN, RANGES, RENDER, PACKAGE)
    return run_pipeline(ws, settings, stages, progress=progress)


def best_of(
    ws: Workspace,
    settings: Settings,
    *,
    progress: ProgressCallback = ignore_progress,
    note: Callable[[str], None] | None = None,
) -> Workspace | None:
    """Rank a whole live session together and render its best clips.

    Returns the best-of project, or None when nothing was recorded.

    Raises:
        ValueError: ``ws`` is not a live session.
        PipelineError: A stage failed.
    """
    from buckclips.live.bestof import build_best_of
    from buckclips.media import find_tools

    if not ws.path("live/session.json").exists():
        raise ValueError(f"{ws.root} is not a live session")
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    return build_best_of(ws, settings, tools, progress=progress, note=note)


#: A live session whose ``session.json`` was written this recently counts as running.
LIVE_FRESH_S = 60.0


def live_session_running(ws: Workspace) -> bool:
    """Whether a live session looks like it's still being recorded (by any process)."""
    import time

    from buckclips.models import LiveSession
    from buckclips.pipeline import read_model

    path = ws.path("live/session.json")
    if not path.exists():
        return False
    state = read_model(path, LiveSession)
    return state.status in ("starting", "recording", "reconnecting") and (
        time.time() - path.stat().st_mtime < LIVE_FRESH_S
    )


def request_live_clip(ws: Workspace, seconds: float) -> None:
    """Ask the process recording ``ws`` to clip the last ``seconds`` ("clip that!").

    The running session picks the request file up within seconds, so it stays the only
    writer of ``live/clips.json``.
    """
    import json
    import time

    from buckclips.live.clipper import REQUESTS_DIR

    req = ws.path(REQUESTS_DIR)
    req.mkdir(parents=True, exist_ok=True)
    (req / f"{time.time_ns()}.json").write_text(json.dumps({"seconds": seconds}))


def clip_finished_session(ws: Workspace, settings: Settings, seconds: float) -> LiveClip | None:
    """Make a manual clip of the last ``seconds`` of a session that is not running.

    Returns the :class:`~buckclips.models.LiveClip`, or None when nothing was recorded.
    """
    from buckclips.live.clipper import LiveClipper
    from buckclips.media import find_tools

    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    return LiveClipper(ws, settings, tools).clip_now(seconds)
