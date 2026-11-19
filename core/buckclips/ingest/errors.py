"""User-facing ingest errors."""

from __future__ import annotations


class IngestError(RuntimeError):
    """A source can't be ingested. ``hint`` tells the user what to do about it."""

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message if hint is None else f"{message} ({hint})")
        self.message = message
        self.hint = hint
