"""Building the web UI from a git checkout (``buckclips serve --build-ui``).

Release wheels ship the built UI in ``buckclips_server/static``. In a clone it's
built on demand from ``web/`` with pnpm (or npm), so minified output never lands in
git (ADR 0028).
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"


def web_dir() -> Path | None:
    """``web/`` of a git checkout, if this package runs from one."""
    path = Path(__file__).resolve().parent.parent.parent / "web"
    return path if (path / "package.json").is_file() else None


def package_manager() -> str | None:
    for name in ("pnpm", "npm"):
        found = shutil.which(name)
        if found:
            return found
    return None


class UIBuildError(RuntimeError):
    """The UI can't be built; the message says what to do."""


def build_ui(say: Callable[[str], None] = print) -> Path:
    """Install the UI's packages, build it and copy it into ``buckclips_server/static``.

    Returns:
        The static directory.

    Raises:
        UIBuildError: No ``web/`` folder, no Node package manager, or the build failed.
    """
    web = web_dir()
    if web is None:
        raise UIBuildError("no web/ folder next to the server (not a git checkout)")
    pm = package_manager()
    if pm is None:
        raise UIBuildError(
            "building the UI needs Node.js with pnpm or npm (https://nodejs.org); "
            "then run `buckclips serve --build-ui` again"
        )
    say(f"Building the web UI with {Path(pm).name} (first time: about a minute)…")
    for args in ([pm, "install"], [pm, "run", "build"]):
        proc = subprocess.run(args, cwd=web, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
            raise UIBuildError(f"`{' '.join(Path(a).name for a in args)}` failed:\n{tail}")
    out = web / "out"
    if not (out / "index.html").is_file():
        raise UIBuildError("the build finished but web/out/index.html is missing")
    if STATIC.exists():
        shutil.rmtree(STATIC)
    shutil.copytree(out, STATIC)
    return STATIC
