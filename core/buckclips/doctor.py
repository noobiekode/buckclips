"""Environment checks behind ``buckclips doctor``.

Each check returns a :class:`Check` with a status and, when something is wrong, the
exact command or setting that fixes it. Front-ends only render the list.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from buckclips.config import Settings
from buckclips.media import MediaToolError, find_tools, select_encoder
from buckclips.media.tools import FFMPEG_FULL_DIRS

MIN_FFMPEG_MAJOR = 6

# Env var each LiteLLM provider prefix needs. None = no key required (local servers).
_PROVIDER_KEYS: dict[str, str | None] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "xai": "XAI_API_KEY",
    "ollama": None,
    "ollama_chat": None,
    "lm_studio": None,
}


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class Check:
    """Result of one environment check."""

    name: str
    status: CheckStatus
    detail: str
    fix: str | None = None


def _is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _brew_or(apt: str, brew: str) -> str:
    return brew if sys.platform == "darwin" else apt


def libass_fix(settings: Settings, platform_name: str | None = None) -> str:
    """The exact steps to get an ffmpeg with libass on this machine.

    Homebrew's ``ffmpeg`` formula has no libass, so every Mac user hits this; the
    keg-only ``ffmpeg-full`` formula has it and installs alongside without touching
    PATH, which is why discovery looks in its keg directory (ADR 0019).
    """
    plat = platform_name or sys.platform
    pinned = settings.paths.ffmpeg
    if pinned is not None:
        full = next((d / "ffmpeg" for d in FFMPEG_FULL_DIRS if (d / "ffmpeg").is_file()), None)
        target = f" Use {full}, or remove" if full else " Remove"
        return (
            f"paths.ffmpeg is pinned to {pinned}, which has no libass.{target} the "
            "paths.ffmpeg setting (or BUCKCLIPS_PATHS__FFMPEG) so buckclips can pick a "
            "build with libass, then re-run `buckclips doctor`."
        )
    if plat == "darwin":
        return (
            "brew install ffmpeg-full — it installs next to Homebrew's ffmpeg (keg-only: "
            "nothing to unlink, no PATH change) and buckclips uses it automatically. "
            "Then re-run `buckclips doctor`."
        )
    if plat.startswith("win"):
        return (
            "winget install Gyan.FFmpeg (the full build includes libass), open a new "
            "terminal, then re-run `buckclips doctor`."
        )
    return (
        "Install your distribution's ffmpeg (sudo apt install ffmpeg / sudo dnf install "
        "ffmpeg; both include libass) or set paths.ffmpeg to a build with libass, then "
        "re-run `buckclips doctor`."
    )


def check_python() -> Check:
    ver = ".".join(map(str, sys.version_info[:3]))
    return Check("python", CheckStatus.OK, f"{ver} ({platform.machine()})")


def check_ffmpeg(settings: Settings) -> list[Check]:
    """ffmpeg presence, version, filters (incl. libass) and a working encoder."""
    install = _brew_or("sudo apt install ffmpeg", "brew install ffmpeg-full")
    try:
        tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    except MediaToolError as exc:
        return [Check("ffmpeg", CheckStatus.FAIL, str(exc).splitlines()[0], install)]

    checks: list[Check] = []
    too_old = tools.major_version is not None and tools.major_version < MIN_FFMPEG_MAJOR
    checks.append(
        Check(
            "ffmpeg",
            CheckStatus.FAIL if too_old else CheckStatus.OK,
            f"{tools.version} at {tools.ffmpeg}",
            f"Upgrade to ffmpeg {MIN_FFMPEG_MAJOR}+ ({install})." if too_old else None,
        )
    )
    missing = tools.missing_filters()
    checks.append(
        Check(
            "ffmpeg filters",
            CheckStatus.FAIL if missing else CheckStatus.OK,
            f"missing: {', '.join(missing)}" if missing else "all required filters present",
            f"Install a fuller ffmpeg build ({install})." if missing else None,
        )
    )
    checks.append(
        Check(
            "captions (libass)",
            CheckStatus.OK if tools.has_libass else CheckStatus.WARN,
            "subtitles filter available"
            if tools.has_libass
            else f"{tools.ffmpeg} has no libass: clips will render WITHOUT burned-in captions",
            None if tools.has_libass else libass_fix(settings),
        )
    )
    choice = select_encoder(tools, settings.resolved_cache_dir(), settings.render.encoder)
    checks.append(
        Check(
            "video encoder",
            CheckStatus.OK,
            f"{choice.name} ({'hardware' if choice.hardware else 'software'})",
        )
    )
    return checks


def check_js_runtime() -> Check:
    """yt-dlp needs a JS runtime for full YouTube support."""
    for name in ("deno", "node", "bun", "qjs"):
        path = shutil.which(name)
        if path:
            try:
                out = (
                    subprocess.run(
                        [path, "--version"], capture_output=True, text=True, timeout=10, check=False
                    )
                    .stdout.strip()
                    .splitlines()
                )
                version = out[0] if out else "?"
            except (OSError, subprocess.TimeoutExpired):
                version = "?"
            # buckclips passes every installed runtime to yt-dlp (it defaults to deno
            # only), so node or bun really are used.
            return Check("JS runtime (YouTube)", CheckStatus.OK, f"{name} {version} (used)")
    return Check(
        "JS runtime (YouTube)",
        CheckStatus.WARN,
        "none found; some YouTube formats will be unavailable",
        _brew_or("Install deno: https://deno.com", "brew install deno"),
    )


def check_package(dist: str, label: str, fix: str, *, required: bool = False) -> Check:
    try:
        version = importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        status = CheckStatus.FAIL if required else CheckStatus.WARN
        return Check(label, status, "not installed", fix)
    return Check(label, CheckStatus.OK, version)


#: yt-dlp releases are dated; YouTube breaks old ones within weeks.
YTDLP_MAX_AGE_DAYS = 45
YTDLP_UPDATE = "uv lock --upgrade-package yt-dlp && uv sync (Docker: rebuild the image)"


def check_ytdlp(today: date | None = None) -> Check:
    """yt-dlp is installed and recent (its version is its release date)."""
    check = check_package("yt-dlp", "yt-dlp", "uv sync", required=True)
    if check.status is not CheckStatus.OK:
        return check
    try:
        released = datetime.strptime(".".join(check.detail.split(".")[:3]), "%Y.%m.%d").date()
    except ValueError:
        return check
    age = ((today or date.today()) - released).days
    if age > YTDLP_MAX_AGE_DAYS:
        return Check(
            "yt-dlp",
            CheckStatus.WARN,
            f"{check.detail} is {age} days old; YouTube downloads may fail (HTTP 403)",
            YTDLP_UPDATE,
        )
    return check


def check_transcription() -> Check:
    """At least one local transcription backend, or note that the API backend is used."""
    if _is_apple_silicon():
        if importlib.util.find_spec("mlx_whisper"):
            return Check("transcription", CheckStatus.OK, "mlx-whisper (Apple Silicon)")
        fix = "uv sync  (installs mlx-whisper automatically on Apple Silicon)"
    else:
        fix = "uv sync --extra cuda   (or --extra cpu)"
    if importlib.util.find_spec("faster_whisper"):
        return Check("transcription", CheckStatus.OK, "faster-whisper")
    return Check(
        "transcription",
        CheckStatus.WARN,
        "no local backend installed; a hosted API backend must be configured",
        fix,
    )


def check_api_keys(settings: Settings, environ: dict[str, str] | None = None) -> list[Check]:
    """Whether each model role's provider key is present (values are never shown)."""
    env = dict(os.environ) if environ is None else environ
    results: list[Check] = []
    seen: set[str] = set()
    from buckclips.providers import local

    for role, model in settings.models.model_dump().items():
        provider = model.split("/", 1)[0] if "/" in model else "openai"
        if provider in seen:
            continue
        seen.add(provider)
        kind = local.kind_of(model)
        if kind is not None:
            base = local.base_url(kind, settings)
            trouble = local.problem(kind, base)
            label = f"Local AI ({provider})"
            if trouble is None:
                results.append(Check(label, CheckStatus.OK, f"free, on this computer ({base})"))
            else:
                start = (
                    "Start Ollama (the app, or `ollama serve`)"
                    if kind == "ollama"
                    else "Start your model server"
                )
                fix = f"{start}, or set local.api_base to where it runs."
                results.append(Check(label, CheckStatus.WARN, f"{trouble} (role '{role}')", fix))
            continue
        var = _PROVIDER_KEYS.get(provider, f"{provider.upper()}_API_KEY")
        label = f"API key ({provider})"
        if var is None:
            results.append(Check(label, CheckStatus.OK, "no key needed"))
        elif env.get(var):
            results.append(Check(label, CheckStatus.OK, f"{var} is set"))
        else:
            from buckclips.apikeys import keychain_available

            where = (
                f"Add {var} in the web app (Settings → API keys) or to .env"
                if keychain_available()
                # Docker or a headless server: the web app can't save keys there.
                else f"Add {var} to .env (with Docker: next to docker-compose.yml, then "
                "`docker compose up -d` again)"
            )
            results.append(
                Check(
                    label,
                    CheckStatus.WARN,
                    f"{var} is not set (needed for role '{role}': {model})",
                    f"{where}, or use a free model on this computer (Settings → Free "
                    "local AI, docs/providers.md). Clips are still found from signals "
                    "alone without an LLM.",
                )
            )
    return results


def check_caption_font(settings: Settings) -> Check:
    """Render one caption frame and confirm libass picked the bundled font.

    Without the bundled font, captions silently fall back to a system font: they still
    appear, but look different and may lack Devanagari.
    """
    import subprocess
    import tempfile
    from pathlib import Path

    from buckclips.media import escape_filter_value
    from buckclips.render.captions import fonts_dir

    label = "caption font"
    fonts = fonts_dir()
    if not (fonts / "Poppins-ExtraBold.ttf").is_file():
        return Check(label, CheckStatus.FAIL, f"bundled font missing in {fonts}",
                     "Reinstall buckclips (uv sync --reinstall).")  # fmt: skip
    try:
        tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    except MediaToolError:
        return Check(label, CheckStatus.WARN, "skipped: ffmpeg not found")
    if not tools.has_libass:
        return Check(label, CheckStatus.WARN, "skipped: no libass (see captions above)")
    with tempfile.TemporaryDirectory() as tmp:
        ass = Path(tmp) / "t.ass"
        ass.write_text(
            "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Main,Poppins ExtraBold,40\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Text\n"
            "Dialogue: 0,0:00:00.00,0:00:01.00,Main,भाई ok\n",
            encoding="utf-8",
        )
        vf = (f"subtitles=filename={escape_filter_value(str(ass))}"
              f":fontsdir={escape_filter_value(str(fonts))}")  # fmt: skip
        proc = subprocess.run(
            [str(tools.ffmpeg), "-hide_banner", "-v", "verbose", "-f", "lavfi", "-i",
             "color=s=320x180:d=0.1", "-vf", vf, "-frames:v", "1", "-f", "null", "-"],
            capture_output=True, text=True, check=False, timeout=30,
        )  # fmt: skip
    picked = [line for line in proc.stderr.splitlines() if "fontselect:" in line]
    if proc.returncode == 0 and any("Poppins-ExtraBold" in line for line in picked):
        return Check(label, CheckStatus.OK, "bundled Poppins used by libass")
    return Check(
        label,
        CheckStatus.WARN,
        "libass did not use the bundled font; captions will use a system font",
        "Check that fontconfig is installed (Linux: apt install fontconfig).",
    )


def check_face_model() -> Check:
    """The bundled face detector loads (facecam layouts need it)."""
    try:
        from buckclips.layout.facecam import YuNetDetector

        YuNetDetector()
    except Exception as exc:  # optional feature: report, don't crash doctor
        return Check("face detector", CheckStatus.WARN, f"unavailable: {exc}",
                     "Facecam layouts will be skipped. Try `uv sync --reinstall`.")  # fmt: skip
    return Check("face detector", CheckStatus.OK, "YuNet (bundled)")


def run_checks(settings: Settings) -> list[Check]:
    """Run every check, in display order."""
    return [
        check_python(),
        *check_ffmpeg(settings),
        check_caption_font(settings),
        check_face_model(),
        check_ytdlp(),
        check_js_runtime(),
        check_transcription(),
        *check_api_keys(settings),
    ]
