"""Create or reopen the workspace for a source.

Front-ends call :func:`open_project` and then :func:`buckclips.pipeline.run_pipeline`;
this keeps "which folder does this URL live in" in one place.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from buckclips.config import Settings
from buckclips.ingest import clip_range, import_chat_file, is_local_source
from buckclips.ingest.clip_range import clock
from buckclips.models import StageRecord
from buckclips.pipeline import Workspace, make_project_id, write_json_atomic
from buckclips.providers import CostMeter

RUN_SUMMARY_JSON = "run_summary.json"


def normalise_source(source: str) -> str:
    """Absolute path for local files (so ``./a.mp4`` and ``a.mp4`` match), URL as-is."""
    if is_local_source(source):
        return str(Path(source).expanduser().resolve())
    return source.strip()


def _url_label(url: str) -> str:
    """Readable label for a URL, e.g. ``youtube-jNQXAC9IVRw`` or ``twitch-videos-123``."""
    parsed = urlparse(url)
    host = parsed.netloc.lower().removeprefix("www.").removeprefix("m.")
    site = host.split(".")[-2] if host.count(".") >= 1 else host
    video = parse_qs(parsed.query).get("v", [None])[0]
    if video:
        return f"{site}-{video}"
    tail = [p for p in parsed.path.split("/") if p][-2:]
    return "-".join([site, *tail]) if tail else site


def project_id_for(source: str, part: tuple[float, float | None] | None = None) -> str:
    """The project id :func:`open_project` uses for ``source`` (nothing is created).

    Clipping only part of a video (``part`` = from, to in seconds) is its own project,
    so clips of 1:20:00-2:05:00 don't replace those of another part.
    """
    normalised = normalise_source(source)
    title = Path(normalised).stem if is_local_source(normalised) else _url_label(normalised)
    if part is None:
        return make_project_id(normalised, title)
    a, b = part
    span = f"{clock(a)}-{clock(b) if b else 'end'}"
    return make_project_id(f"{normalised}#t={a:g}-{b or 0:g}", f"{title} {span.replace(':', '.')}")


def open_project(
    source: str,
    settings: Settings,
    *,
    project_id: str | None = None,
    chat_file: Path | None = None,
) -> Workspace:
    """Open (or create) the project workspace for ``source``.

    Args:
        source: URL or local file path.
        settings: Effective settings (for ``paths.workspace_root``).
        project_id: Explicit id; defaults to a stable id derived from the source.
        chat_file: Chat replay file to import (copied into the workspace).

    Returns:
        The workspace.
    """
    pid = project_id or project_id_for(source, clip_range.wanted(settings))
    root = settings.paths.workspace_root.expanduser() / pid
    ws = Workspace.open_or_create(root, source=normalise_source(source))
    if chat_file is not None:
        import_chat_file(ws.root, chat_file)
    return ws


def write_run_summary(
    ws: Workspace, records: dict[str, StageRecord], meter: CostMeter | None
) -> dict[str, Any]:
    """Write ``run_summary.json``: stage outcomes, warnings and LLM spend for this run."""
    summary: dict[str, Any] = {
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stages": {
            name: {
                "status": r.status.value,
                "duration_s": r.duration_s,
                "warnings": r.warnings,
            }
            for name, r in records.items()
        },
        "llm": meter.summary() if meter is not None else None,
    }
    write_json_atomic(ws.path(RUN_SUMMARY_JSON), summary)
    return summary
