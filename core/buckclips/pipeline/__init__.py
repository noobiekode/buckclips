"""Workspace, stage registry and runner (ADR 0003).

Public interface::

    from buckclips.pipeline import Workspace, Stage, StageContext, run_pipeline
"""

from buckclips.pipeline.events import ProgressCallback, ProgressEvent, ProgressKind
from buckclips.pipeline.io import read_model, write_json_atomic, write_model
from buckclips.pipeline.runner import PipelineError, mark_interrupted, run_pipeline
from buckclips.pipeline.stage import Stage, StageContext
from buckclips.pipeline.workspace import Workspace, make_project_id

__all__ = [
    "PipelineError",
    "ProgressCallback",
    "ProgressEvent",
    "ProgressKind",
    "Stage",
    "StageContext",
    "Workspace",
    "make_project_id",
    "mark_interrupted",
    "read_model",
    "run_pipeline",
    "write_json_atomic",
    "write_model",
]
