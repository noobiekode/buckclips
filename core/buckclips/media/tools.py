"""Locate ffmpeg/ffprobe and describe what the build can do.

Homebrew's default ``ffmpeg`` ships without libass (no ``subtitles`` filter), while
the keg-only ``ffmpeg-full`` build has it but isn't on PATH. We therefore look in
known full-build locations before falling back to PATH (ADR 0019).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

# Filters the pipeline relies on; doctor reports any that are missing.
REQUIRED_FILTERS = ("ebur128", "loudnorm", "scdet", "sendcmd", "crop", "scale", "overlay")
CAPTION_FILTER = "subtitles"  # needs libass

_FULL_BUILD_DIRS = (
    Path("/opt/homebrew/opt/ffmpeg-full/bin"),
    Path("/usr/local/opt/ffmpeg-full/bin"),
)


class MediaToolError(RuntimeError):
    """ffmpeg/ffprobe is missing or a command failed. ``stderr`` holds the tail of its log."""

    def __init__(self, message: str, stderr: str = "") -> None:
        super().__init__(message if not stderr else f"{message}\n{stderr}")
        self.stderr = stderr


@dataclass(frozen=True)
class FFmpegTools:
    """Resolved binaries plus build capabilities."""

    ffmpeg: Path
    ffprobe: Path
    version: str
    major_version: int | None
    filters: frozenset[str] = field(default_factory=frozenset)
    encoders: frozenset[str] = field(default_factory=frozenset)

    @property
    def has_libass(self) -> bool:
        """Whether burned-in captions are possible."""
        return CAPTION_FILTER in self.filters

    def missing_filters(self) -> list[str]:
        return [f for f in REQUIRED_FILTERS if f not in self.filters]


def _run_capture(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)
    return proc.stdout + proc.stderr


def _parse_list(output: str) -> frozenset[str]:
    # `ffmpeg -filters` / `-encoders` print "<flags> <name> <description>" rows
    # after a legend; the name is always the second whitespace-separated token.
    names = set()
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 3 and re.fullmatch(r"[A-Z.|]{2,8}", parts[0]):
            names.add(parts[1])
    return frozenset(names)


def _candidate_ffmpegs(explicit: Path | None) -> list[Path]:
    if explicit is not None:
        return [explicit]
    found = [d / "ffmpeg" for d in _FULL_BUILD_DIRS if (d / "ffmpeg").is_file()]
    on_path = shutil.which("ffmpeg")
    if on_path:
        found.append(Path(on_path))
    return found


@cache
def _describe(ffmpeg: Path, ffprobe: Path) -> FFmpegTools:
    banner = _run_capture([str(ffmpeg), "-hide_banner", "-version"])
    match = re.search(r"ffmpeg version (\S+)", banner)
    version = match.group(1) if match else "unknown"
    major = re.match(r"n?(\d+)", version)
    return FFmpegTools(
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
        version=version,
        major_version=int(major.group(1)) if major else None,
        filters=_parse_list(_run_capture([str(ffmpeg), "-hide_banner", "-filters"])),
        encoders=_parse_list(_run_capture([str(ffmpeg), "-hide_banner", "-encoders"])),
    )


def find_tools(ffmpeg: Path | None = None, ffprobe: Path | None = None) -> FFmpegTools:
    """Find ffmpeg and ffprobe, preferring builds with libass.

    Args:
        ffmpeg: Explicit ffmpeg path (from settings); disables auto-detection.
        ffprobe: Explicit ffprobe path; defaults to the one next to ffmpeg.

    Returns:
        The resolved tools and their capabilities (cached per path pair).

    Raises:
        MediaToolError: No usable ffmpeg/ffprobe was found.
    """
    candidates = _candidate_ffmpegs(ffmpeg)
    if not candidates:
        raise MediaToolError(
            "ffmpeg not found. Install it (macOS: `brew install ffmpeg-full`, "
            "Debian/Ubuntu: `sudo apt install ffmpeg`) or set BUCKCLIPS_PATHS__FFMPEG."
        )
    described: list[FFmpegTools] = []
    for candidate in candidates:
        if not candidate.is_file():
            continue
        probe = ffprobe or candidate.with_name("ffprobe")
        if not probe.is_file():
            which = shutil.which("ffprobe")
            if which is None:
                continue
            probe = Path(which)
        tools = _describe(candidate, probe)
        if tools.has_libass or ffmpeg is not None:
            return tools
        described.append(tools)
    if described:
        return described[0]
    raise MediaToolError(f"no working ffmpeg/ffprobe pair found among: {candidates}")


def run_ffmpeg(tools: FFmpegTools, args: list[str], *, timeout: float | None = None) -> None:
    """Run ffmpeg with ``args`` (no shell), raising with the log tail on failure.

    ``-hide_banner -nostdin -y`` are always prepended: never prompt, always overwrite
    (outputs live in the workspace and are regenerated deliberately).
    """
    cmd = [str(tools.ffmpeg), "-hide_banner", "-nostdin", "-y", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise MediaToolError(f"ffmpeg exited with {proc.returncode}", tail)
