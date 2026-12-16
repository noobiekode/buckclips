"""Render pipeline progress events in the terminal."""

from __future__ import annotations

from types import TracebackType

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)

from buckclips.pipeline import ProgressEvent, ProgressKind


class StageProgress:
    """A context manager whose ``__call__`` is a pipeline progress callback."""

    def __init__(self, console: Console) -> None:
        self._console = console
        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("[bold]{task.fields[stage]:<18}"),
            BarColumn(),
            TextColumn("{task.description}"),
            TimeElapsedColumn(),
            console=console,
            transient=False,
        )
        self._tasks: dict[str, TaskID] = {}

    def __enter__(self) -> StageProgress:
        self._progress.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._progress.stop()

    def __call__(self, event: ProgressEvent) -> None:
        task = self._tasks.get(event.stage)
        if event.kind is ProgressKind.SKIPPED:
            self._console.print(f"  [dim]{event.stage:<18} cached[/]")
            return
        if event.kind is ProgressKind.WARNING:
            self._console.print(f"  [yellow]warning[/] {event.stage}: {event.message}")
            return
        if task is None:
            task = self._progress.add_task("", total=1.0, stage=event.stage)
            self._tasks[event.stage] = task
        if event.kind is ProgressKind.PROGRESS:
            if event.fraction is None:
                self._progress.update(task, description=event.message)
            else:
                self._progress.update(task, completed=event.fraction, description=event.message)
        elif event.kind is ProgressKind.FINISHED:
            self._progress.update(task, completed=1.0, description="[green]done")
        elif event.kind is ProgressKind.FAILED:
            self._progress.update(task, description=f"[red]failed[/] {event.message}")


class PhasedProgress:
    """A progress callback that can pause its display (e.g. to ask a question).

    The display starts on the first event and again on the first event after
    :meth:`pause`, so a prompt between two groups of stages isn't drawn over.
    """

    def __init__(self, console: Console) -> None:
        self._console = console
        self._current: StageProgress | None = None

    def __call__(self, event: ProgressEvent) -> None:
        if self._current is None:
            self._current = StageProgress(self._console).__enter__()
        self._current(event)

    def pause(self) -> None:
        if self._current is not None:
            self._current.__exit__(None, None, None)
            self._current = None

    def __enter__(self) -> PhasedProgress:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.pause()
