"""Run stages in order with caching, progress events and manifest bookkeeping.

The CLI and the server worker both call :func:`run_pipeline`; there is no second
copy of the orchestration logic anywhere (ADR 0003).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from buckclips.config import Settings
from buckclips.models import StageRecord, StageStatus
from buckclips.pipeline.events import (
    ProgressCallback,
    ProgressEvent,
    ProgressKind,
    ignore_progress,
)
from buckclips.pipeline.stage import Stage, StageContext
from buckclips.pipeline.workspace import Workspace
from buckclips.redact import redact

log = logging.getLogger(__name__)

# Files above this size are fingerprinted by size+mtime instead of content: hashing
# a multi-GB VOD on every run would cost more than the stages it protects.
_CONTENT_HASH_LIMIT = 64 * 1024 * 1024


class PipelineError(RuntimeError):
    """A stage failed. ``stage`` names it; the original exception is chained."""

    def __init__(self, stage: str, message: str) -> None:
        super().__init__(f"stage '{stage}' failed: {message}")
        self.stage = stage


def _fingerprint(path: Path) -> str:
    if not path.exists():
        return "absent"
    if path.is_dir():
        # Directory inputs (e.g. plans/) hash their file listing recursively.
        parts = [
            f"{p.relative_to(path)}:{_fingerprint(p)}"
            for p in sorted(path.rglob("*"))
            if p.is_file()
        ]
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()
    stat = path.stat()
    if stat.st_size > _CONTENT_HASH_LIMIT:
        return f"stat:{stat.st_size}:{stat.st_mtime_ns}"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_cache_key(stage: Stage, workspace: Workspace, settings: Settings) -> str:
    """Hash of stage version, relevant settings and input artifact fingerprints."""
    payload = {
        "stage": stage.name,
        "version": stage.version,
        "config": settings.section_dump(*stage.config_sections),
        "inputs": {rel: _fingerprint(workspace.path(rel)) for rel in stage.inputs},
        "extra": stage.extra_key(settings) if stage.extra_key else None,
    }
    blob = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()


def _outputs_exist(stage: Stage, workspace: Workspace) -> bool:
    return all(workspace.path(rel).exists() for rel in stage.outputs)


def run_pipeline(
    workspace: Workspace,
    settings: Settings,
    stages: Sequence[Stage],
    *,
    only: Iterable[str] | None = None,
    force: Iterable[str] = (),
    progress: ProgressCallback = ignore_progress,
    resources: dict[str, Any] | None = None,
) -> dict[str, StageRecord]:
    """Run ``stages`` in order, skipping those whose cache key is unchanged.

    Args:
        workspace: Project workspace.
        settings: Effective settings.
        stages: Ordered stage list.
        only: If given, run only these stage names (others are left untouched).
        force: Stage names to re-run even when cached.
        progress: Callback receiving :class:`ProgressEvent`s.
        resources: Run-scoped objects shared by all stages (``StageContext.resources``),
            e.g. ``{"cost_meter": CostMeter(...)}`` so one cost cap spans the run.

    Returns:
        The final record for every stage that was considered.

    Raises:
        PipelineError: A stage raised. Its record is saved as ``failed`` first, and
            stages after it are not run.
    """
    selected = set(only) if only is not None else None
    forced = set(force)
    manifest = workspace.load_manifest()
    results: dict[str, StageRecord] = {}

    for stage in stages:
        if selected is not None and stage.name not in selected:
            continue
        key = compute_cache_key(stage, workspace, settings)
        previous = manifest.stages.get(stage.name)
        if (
            stage.name not in forced
            and previous is not None
            and previous.status in (StageStatus.DONE, StageStatus.PARTIAL)
            and previous.cache_key == key
            and _outputs_exist(stage, workspace)
        ):
            progress(ProgressEvent(stage=stage.name, kind=ProgressKind.SKIPPED, message="cached"))
            results[stage.name] = previous
            continue

        record = StageRecord(
            status=StageStatus.RUNNING, cache_key=key, started_at=datetime.now(UTC)
        )
        manifest.stages[stage.name] = record
        workspace.save_manifest(manifest)
        progress(ProgressEvent(stage=stage.name, kind=ProgressKind.STARTED))

        ctx = StageContext(
            workspace=workspace,
            settings=settings,
            stage_name=stage.name,
            _progress=progress,
            resources=resources if resources is not None else {},
        )
        t0 = time.monotonic()
        try:
            stage.run(ctx)
            missing = [rel for rel in stage.outputs if not workspace.path(rel).exists()]
            if missing:
                raise RuntimeError(f"stage did not write declared outputs: {missing}")
        except Exception as exc:
            record.status = StageStatus.FAILED
            record.error = redact(f"{type(exc).__name__}: {exc}")
            record.warnings = ctx.warnings
            record.finished_at = datetime.now(UTC)
            record.duration_s = round(time.monotonic() - t0, 3)
            workspace.save_manifest(manifest)
            progress(
                ProgressEvent(stage=stage.name, kind=ProgressKind.FAILED, message=record.error)
            )
            log.debug("stage %s failed", stage.name, exc_info=True)
            raise PipelineError(stage.name, record.error) from exc

        record.status = StageStatus.PARTIAL if ctx.partial_reason else StageStatus.DONE
        if ctx.retry:
            record.cache_key = None  # never matches: the stage runs again next time
        record.warnings = ctx.warnings
        record.finished_at = datetime.now(UTC)
        record.duration_s = round(time.monotonic() - t0, 3)
        workspace.save_manifest(manifest)
        progress(ProgressEvent(stage=stage.name, kind=ProgressKind.FINISHED, fraction=1.0))
        results[stage.name] = record

    return results


def mark_interrupted(workspace: Workspace, reason: str) -> list[str]:
    """Mark stages left ``running`` (their process was killed) as failed.

    A cancelled job or a crash can't update the manifest itself; whoever notices calls
    this so the project doesn't look busy forever. The next run re-runs those stages.

    Returns:
        The names of the stages that were changed.
    """
    if not workspace.manifest_path.exists():
        return []
    manifest = workspace.load_manifest()
    changed = []
    for name, record in manifest.stages.items():
        if record.status is StageStatus.RUNNING:
            record.status = StageStatus.FAILED
            record.error = reason
            record.finished_at = datetime.now(UTC)
            changed.append(name)
    if changed:
        workspace.save_manifest(manifest)
    return changed
