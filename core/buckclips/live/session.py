"""Workspaces for live sessions: one per recording, named by channel and start time."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path

from buckclips.config import Settings
from buckclips.pipeline import Workspace


def session_id(label: str, started: datetime) -> str:
    """e.g. ``live-gamerfleet-20261124-2130``: a channel streams many times, so the
    start time is part of the name (VOD projects are keyed by URL instead)."""
    ascii_text = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:32].strip("-") or "stream"
    return f"live-{slug}-{started:%Y%m%d-%H%M}"


def url_label(source: str) -> str:
    """A readable name for a live URL: the channel part of the path, if any."""
    parts = [p for p in re.split(r"[/?=&]", source.split("://", 1)[-1]) if p][1:]
    keep = [p for p in parts if p not in ("watch", "live", "v", "c", "channel", "stream")]
    return keep[0] if keep else "stream"


def open_session(
    source: str, settings: Settings, started: datetime, label: str | None = None
) -> Workspace:
    """Create the workspace for a new live session.

    ``started`` should be local time: folder names are for people.
    """
    name = session_id(label or url_label(source), started)
    root = Path(settings.paths.workspace_root) / name
    return Workspace.open_or_create(root, source=source)
