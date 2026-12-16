"""Pick a working H.264 encoder by actually trying it.

Listing an encoder in ``ffmpeg -encoders`` only proves it was compiled in, not that
the hardware/driver works (e.g. NVENC compiled in but no NVIDIA GPU). So each
candidate gets a one-second synthetic test encode, and the first that succeeds is
cached per ffmpeg build (ADR 0005).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from buckclips.media.tools import FFmpegTools

# Hardware first, software last. VideoToolbox only exists on macOS, NVENC/QSV/VAAPI
# elsewhere; the -encoders listing filters this list per build.
_CANDIDATES_DARWIN = ("h264_videotoolbox", "libx264")
_CANDIDATES_OTHER = ("h264_nvenc", "h264_qsv", "libx264")
_CACHE_TTL_S = 7 * 24 * 3600

# Errors that mean "this machine can't use the encoder right now" but might next
# time (GPU busy / out of memory). Caching a transient NVENC OOM as "no NVENC"
# would silently fall back to x264 for days, so we don't cache these.
_TRANSIENT_MARKERS = ("out of memory", "resource busy", "temporarily unavailable")


@dataclass(frozen=True)
class EncoderChoice:
    """The encoder to use and the ffmpeg arguments that configure it."""

    name: str
    hardware: bool

    def video_args(self, *, quality: str = "high") -> list[str]:
        """Output arguments for this encoder.

        ``quality`` is "high" (final renders) or "draft" (previews). Values are tuned
        for 1080p social video; ``-pix_fmt yuv420p`` is required for compatibility
        with phones and browsers (and NVENC otherwise emits garbled colour).
        """
        high = quality == "high"
        if self.name == "h264_videotoolbox":
            # VideoToolbox's constant-quality mode (-q:v, 1-100, higher = better)
            # is supported on Apple Silicon; allow_sw lets it fall back gracefully.
            return ["-c:v", self.name, "-q:v", "65" if high else "50", "-allow_sw", "1",
                    "-pix_fmt", "yuv420p"]  # fmt: skip
        if self.name == "h264_nvenc":
            return ["-c:v", self.name, "-preset", "p5" if high else "p2", "-rc", "vbr",
                    "-cq", "21" if high else "27", "-b:v", "0", "-pix_fmt", "yuv420p"]  # fmt: skip
        if self.name == "h264_qsv":
            return ["-c:v", self.name, "-global_quality", "21" if high else "27",
                    "-pix_fmt", "nv12"]  # fmt: skip
        return ["-c:v", "libx264", "-preset", "medium" if high else "veryfast",
                "-crf", "19" if high else "24", "-pix_fmt", "yuv420p"]  # fmt: skip


def _candidates() -> tuple[str, ...]:
    return _CANDIDATES_DARWIN if sys.platform == "darwin" else _CANDIDATES_OTHER


def probe_encoder(tools: FFmpegTools, name: str) -> tuple[bool, bool]:
    """Try a one-second encode with ``name``.

    Returns:
        ``(works, transient_failure)``.
    """
    pix_fmt = "nv12" if name == "h264_qsv" else "yuv420p"
    cmd = [
        str(tools.ffmpeg), "-hide_banner", "-nostdin", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=256x256:r=30", "-t", "1",
        "-c:v", name, "-pix_fmt", pix_fmt, "-f", "null", "-",
    ]  # fmt: skip
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
    except subprocess.TimeoutExpired:
        return False, True
    if proc.returncode == 0:
        return True, False
    stderr = proc.stderr.lower()
    return False, any(marker in stderr for marker in _TRANSIENT_MARKERS)


def _cache_path(cache_dir: Path) -> Path:
    return cache_dir / "encoders.json"


def _load_cache(cache_dir: Path) -> dict[str, dict[str, object]]:
    try:
        data = json.loads(_cache_path(cache_dir).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def select_encoder(
    tools: FFmpegTools, cache_dir: Path, requested: str = "auto", *, refresh: bool = False
) -> EncoderChoice:
    """Choose the encoder for rendering.

    Args:
        tools: Resolved ffmpeg.
        cache_dir: Where probe results are cached.
        requested: ``"auto"`` or a specific encoder name (used as-is, unprobed).
        refresh: Ignore cached probe results.

    Returns:
        The first working candidate; libx264 if nothing else works.
    """
    if requested != "auto":
        return EncoderChoice(name=requested, hardware=requested != "libx264")

    key = f"{tools.ffmpeg}|{tools.version}"
    cache = _load_cache(cache_dir)
    entry = cache.get(key)
    if (
        not refresh
        and entry is not None
        and time.time() - float(str(entry.get("at", 0))) < _CACHE_TTL_S
        and isinstance(entry.get("name"), str)
    ):
        name = str(entry["name"])
        return EncoderChoice(name=name, hardware=name != "libx264")

    chosen = "libx264"
    cacheable = True
    for name in _candidates():
        if name not in tools.encoders:
            continue
        works, transient = probe_encoder(tools, name)
        if works:
            chosen = name
            break
        if transient:
            cacheable = False
    if cacheable:
        cache[key] = {"name": chosen, "at": time.time()}
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            _cache_path(cache_dir).write_text(json.dumps(cache, indent=2))
        except OSError:
            pass  # caching is an optimisation; never fail a render over it
    return EncoderChoice(name=chosen, hardware=chosen != "libx264")
