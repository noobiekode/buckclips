"""Atomic artifact reading and writing."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from buckclips.redact import redact

M = TypeVar("M", bound=BaseModel)


def write_text_atomic(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` so readers never observe a partial file.

    The data goes to a temporary file in the same directory (same filesystem,
    so ``os.replace`` is atomic) and is then renamed over the target. Secrets are
    redacted first (see :mod:`buckclips.redact`): every artifact goes through here.
    """
    text = redact(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        Path(tmp_name).replace(path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def write_json_atomic(path: Path, data: Any) -> None:
    """Serialise ``data`` as pretty JSON and write it atomically."""
    write_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def write_model(path: Path, model: BaseModel) -> None:
    """Write a Pydantic model as an artifact file, atomically."""
    write_text_atomic(path, model.model_dump_json(indent=2) + "\n")


def read_model(path: Path, model_type: type[M]) -> M:
    """Read and validate an artifact file.

    Raises:
        FileNotFoundError: The artifact doesn't exist.
        pydantic.ValidationError: The file doesn't match the model (or its schema version).
    """
    return model_type.model_validate_json(path.read_text(encoding="utf-8"))
