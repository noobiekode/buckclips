"""The Stage contract.

A stage is a small object describing what it reads, what it writes and which
settings affect it, plus a ``run`` function. The runner uses that description to
compute cache keys, so a stage re-runs exactly when something it depends on
changed (ADR 0003).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from buckclips.pipeline.events import ProgressCallback, ProgressEvent, ProgressKind
from buckclips.redact import redact

if TYPE_CHECKING:
    from buckclips.config import Settings
    from buckclips.pipeline.workspace import Workspace


@dataclass
class StageContext:
    """Everything a stage needs while running."""

    workspace: Workspace
    settings: Settings
    stage_name: str
    _progress: ProgressCallback
    warnings: list[str] = field(default_factory=list)
    partial_reason: str | None = None
    retry: bool = False
    resources: dict[str, Any] = field(default_factory=dict)
    """Run-scoped shared objects (e.g. the LLM cost meter), set by the caller."""

    def progress(self, fraction: float | None = None, message: str = "") -> None:
        """Report progress within the stage (``fraction`` in 0..1)."""
        if fraction is not None:
            fraction = min(1.0, max(0.0, fraction))
        self._progress(
            ProgressEvent(
                stage=self.stage_name,
                kind=ProgressKind.PROGRESS,
                fraction=fraction,
                message=message,
            )
        )

    def warn(self, message: str) -> None:
        """Record a non-fatal warning (shown to the user, stored in the manifest)."""
        message = redact(message)
        self.warnings.append(message)
        self._progress(
            ProgressEvent(stage=self.stage_name, kind=ProgressKind.WARNING, message=message)
        )

    def mark_partial(self, reason: str) -> None:
        """Declare that the stage finished with degraded output (e.g. budget hit)."""
        self.partial_reason = redact(reason)
        self.warn(reason)

    def retry_next_run(self) -> None:
        """Ask for this stage to run again on the next run, although it finished.

        For output that had to do without something temporary, such as a local model
        server that wasn't running: usable now, and improved once it is back.
        """
        self.retry = True


@dataclass(frozen=True)
class Stage:
    """Declarative description of a pipeline stage.

    Attributes:
        name: Unique id, e.g. ``"transcribe"``.
        run: Function doing the work; must write every path in ``outputs``.
        inputs: Workspace-relative artifact paths this stage reads. Missing optional
            inputs are allowed; they simply contribute "absent" to the cache key.
        outputs: Workspace-relative paths this stage writes. The stage is considered
            cached only if all exist.
        config_sections: Settings sections whose values affect the output.
        version: Bump when the stage's logic changes in a way that should invalidate
            previous outputs.
        extra_key: Optional function adding run-time facts to the cache key, e.g.
            whether an API key is present (so adding a key later re-runs the stage
            instead of serving the no-LLM fallback from cache).
    """

    name: str
    run: Callable[[StageContext], None]
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    config_sections: tuple[str, ...] = ()
    version: int = 1
    extra_key: Callable[[Settings], object] | None = None
