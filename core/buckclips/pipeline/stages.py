"""The default, ordered list of built-in stages used by ``buckclips run``."""

from __future__ import annotations

from buckclips.pipeline.stage import Stage


def default_stages() -> tuple[Stage, ...]:
    """All built-in stages in execution order.

    Imported lazily so ``buckclips.pipeline`` doesn't depend on every stage module.
    """
    from buckclips.detect import DETECT_CANDIDATES, DETECT_RANK
    from buckclips.ingest import INGEST_STAGES
    from buckclips.ingest.ranges import RANGES
    from buckclips.layout import LAYOUT
    from buckclips.package import PACKAGE
    from buckclips.render import PLAN, RENDER
    from buckclips.signals import SIGNALS
    from buckclips.transcribe import TRANSCRIBE

    return (
        *INGEST_STAGES,
        TRANSCRIBE,
        SIGNALS,
        DETECT_CANDIDATES,
        DETECT_RANK,
        LAYOUT,
        PLAN,
        RANGES,
        RENDER,
        PACKAGE,
    )


def stages_until(name: str | None) -> tuple[Stage, ...]:
    """Default stages up to and including ``name`` (all if None).

    Raises:
        ValueError: Unknown stage name.
    """
    stages = default_stages()
    if name is None:
        return stages
    names = [s.name for s in stages]
    if name not in names:
        raise ValueError(f"unknown stage '{name}'; choose from: {', '.join(names)}")
    return stages[: names.index(name) + 1]
