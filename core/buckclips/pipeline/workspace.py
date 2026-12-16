"""Project workspace: one directory per source holding all its artifacts."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from buckclips.models import Manifest
from buckclips.pipeline.io import read_model, write_model

MANIFEST_NAME = "manifest.json"
_SLUG_MAX = 40


def make_project_id(source: str, title: str | None = None) -> str:
    """Derive a stable, filesystem-safe project id.

    The same source always maps to the same id (so re-running reuses cached work);
    a short hash of the source keeps ids unique when titles collide.

    Args:
        source: URL or local path.
        title: Optional human title used for readability.

    Returns:
        e.g. ``"epic-boss-fight-3f9a1c2b"``.
    """
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:8]
    base = title or Path(source.rstrip("/")).stem or "project"
    ascii_text = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:_SLUG_MAX].strip("-")
    return f"{slug or 'project'}-{digest}"


class Workspace:
    """A project directory and its manifest.

    All artifact paths are relative to :attr:`root`; use :meth:`path` to resolve
    them so that stages never build absolute paths by hand.
    """

    def __init__(self, root: Path) -> None:
        # Absolute, so paths from tools that report absolute paths (yt-dlp) can be
        # made workspace-relative with ``relative_to`` whatever the current directory.
        self.root = root.resolve()

    @classmethod
    def open_or_create(cls, root: Path, *, source: str | None = None) -> Workspace:
        """Open an existing workspace or initialise a new one at ``root``."""
        ws = cls(root)
        root.mkdir(parents=True, exist_ok=True)
        if not ws.manifest_path.exists():
            manifest = Manifest.new(
                project_id=root.name, created_at=datetime.now(UTC), source=source
            )
            write_model(ws.manifest_path, manifest)
        return ws

    @property
    def manifest_path(self) -> Path:
        return self.root / MANIFEST_NAME

    def path(self, relative: str | Path) -> Path:
        """Resolve an artifact path inside the workspace.

        Raises:
            ValueError: ``relative`` escapes the workspace (absolute or ``..``).
        """
        rel = Path(relative)
        resolved = (self.root / rel).resolve()
        if rel.is_absolute() or not resolved.is_relative_to(self.root.resolve()):
            raise ValueError(f"artifact path escapes workspace: {relative}")
        return self.root / rel

    def load_manifest(self) -> Manifest:
        return read_model(self.manifest_path, Manifest)

    def save_manifest(self, manifest: Manifest) -> None:
        write_model(self.manifest_path, manifest)
