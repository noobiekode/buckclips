"""Layered, typed settings for buckclips.

Defaults live in ``defaults.toml`` next to this module (never in Python code), so
that every default is visible and overridable in one place (ADR 0017).

Precedence, lowest to highest:

1. ``defaults.toml`` (shipped)
2. user config (``platformdirs`` config dir / ``config.toml``)
3. project config (``./buckclips.toml`` or an explicit path)
4. environment variables ``BUCKCLIPS_<SECTION>__<KEY>`` (``.env`` is loaded first)
5. explicit overrides passed by the caller (CLI flags, API fields)
"""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from platformdirs import user_cache_dir, user_config_dir
from pydantic import BaseModel, ConfigDict, Field

ENV_PREFIX = "BUCKCLIPS_"
APP_NAME = "buckclips"


class _Section(BaseModel):
    # forbid unknown keys so typos in user TOML fail loudly instead of being ignored
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class PathsSettings(_Section):
    workspace_root: Path = Field(description="Directory where project workspaces are created.")
    ffmpeg: Path | None = Field(None, description="ffmpeg binary; auto-detected when unset.")
    ffprobe: Path | None = Field(None, description="ffprobe binary; defaults to next to ffmpeg.")
    cache_dir: Path | None = Field(
        None, description="Cache for models and probes; platform cache dir when unset."
    )


class IngestSettings(_Section):
    download_mode: Literal["auto", "full", "staged"] = Field(
        description="How sources are downloaded (ADR 0007)."
    )
    staged_threshold_min: float = Field(
        gt=0, description="In auto mode, sources longer than this use staged download."
    )
    max_height: int = Field(gt=0, description="Highest video height fetched for rendering.")
    proxy_height: int = Field(gt=0, description="Height of the low-res analysis proxy.")
    range_padding_s: float = Field(ge=0, description="Padding around downloaded clip ranges.")
    cookies_from_browser: str | None = Field(
        None, description="Browser to read cookies from (chrome, firefox, safari, …)."
    )
    cookies_file: Path | None = Field(None, description="Netscape-format cookies.txt file.")


class TranscribeSettings(_Section):
    backend: str = Field(
        description='"auto" (mlx on Apple Silicon, else faster-whisper, else api), '
        '"mlx", "faster-whisper", "api", or a plugin name.'
    )
    language: str = Field(description='ISO 639-1 code to force, or "auto" to detect.')
    chunk_minutes: float = Field(
        gt=0, le=12, description="Chunk length; chunks are checkpointed for resume."
    )
    mlx_model: str = Field(description="Hugging Face repo of the MLX Whisper model.")
    faster_whisper_model: str = Field(description="faster-whisper model size or path.")
    faster_whisper_device: str = Field(description='"auto", "cuda" or "cpu".')
    faster_whisper_compute_type: str = Field(description='"default", "float16", "int8", …')
    api_model: str = Field(description="LiteLLM transcription model for the api backend.")

    def forced_language(self) -> str | None:
        return None if self.language == "auto" else self.language


class SignalSettings(_Section):
    hop_s: float = Field(gt=0, le=5, description="Time resolution of every signal series (s).")
    disabled: list[str] = Field(
        default_factory=list, description='Signal names to skip, e.g. ["video.cuts"].'
    )


class RenderSettings(_Section):
    max_height: int = Field(gt=0, description="Maximum output height.")
    max_fps: float = Field(gt=0, description="Source frame rate is kept up to this cap.")
    encoder: str = Field(description='"auto" or an ffmpeg encoder name such as "libx264".')


class ChatSettings(_Section):
    experimental_fetchers: bool = Field(
        description="Enable undocumented Twitch/Kick chat fetchers (ADR 0008)."
    )


class ModelRoles(_Section):
    bulk: str = Field(description="LiteLLM model for bulk window scoring.")
    rank: str = Field(description="LiteLLM model for final comparative ranking.")
    vision: str = Field(description="LiteLLM model (with vision) for frame review.")
    package: str = Field(description="LiteLLM model for titles, captions and hashtags.")


class CostSettings(_Section):
    max_usd_per_run: float = Field(ge=0, description="LLM spend cap per run; 0 disables it.")
    confirm_above_usd: float = Field(ge=0, description="Confirm before runs estimated above.")
    unpriced_input_per_mtok: float = Field(ge=0, description="Assumed price for unknown models.")
    unpriced_output_per_mtok: float = Field(ge=0, description="Assumed price for unknown models.")


class ModelPrice(_Section):
    """USD per million tokens, optionally with a higher tier above a prompt size."""

    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)
    tier_threshold_tokens: int | None = Field(None, gt=0)
    tier_input_per_mtok: float | None = Field(None, ge=0)
    tier_output_per_mtok: float | None = Field(None, ge=0)


class Settings(_Section):
    """All buckclips settings. Build with :func:`load_settings`."""

    paths: PathsSettings
    ingest: IngestSettings
    transcribe: TranscribeSettings
    signals: SignalSettings
    render: RenderSettings
    chat: ChatSettings
    models: ModelRoles
    cost: CostSettings
    pricing: dict[str, ModelPrice] = Field(default_factory=dict)

    def resolved_cache_dir(self) -> Path:
        """Return the cache directory, creating it if needed."""
        path = self.paths.cache_dir or Path(user_cache_dir(APP_NAME))
        path.mkdir(parents=True, exist_ok=True)
        return path

    def section_dump(self, *names: str) -> dict[str, Any]:
        """JSON-safe dump of selected sections; used for stage cache keys."""
        data = self.model_dump(mode="json")
        return {name: data[name] for name in names}


def default_user_config_path() -> Path:
    """Path of the per-user config file (may not exist)."""
    return Path(user_config_dir(APP_NAME)) / "config.toml"


def _read_defaults() -> dict[str, Any]:
    text = resources.files("buckclips").joinpath("defaults.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)


def _read_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        return tomllib.load(fh)


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base`` (override wins)."""
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _parse_env_value(raw: str) -> Any:
    # JSON lets users set lists/numbers/bools/null precisely; anything that isn't
    # valid JSON is passed through as a string and pydantic coerces it.
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def env_overrides(environ: Mapping[str, str]) -> dict[str, Any]:
    """Translate ``BUCKCLIPS_SECTION__KEY=value`` variables into a nested dict.

    Empty values are ignored so that a blank line copied from ``.env.example``
    doesn't override a default with an empty string.
    """
    result: dict[str, Any] = {}
    for name, raw in environ.items():
        if not name.startswith(ENV_PREFIX) or raw == "":
            continue
        parts = [p.lower() for p in name[len(ENV_PREFIX) :].split("__") if p]
        if len(parts) < 2:
            continue
        node = result
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = _parse_env_value(raw)
    return result


def load_settings(
    project_config: Path | None = None,
    overrides: Mapping[str, Any] | None = None,
    *,
    user_config: Path | None = None,
    environ: Mapping[str, str] | None = None,
    load_dotenv_file: bool = True,
) -> Settings:
    """Build :class:`Settings` from all layers.

    Args:
        project_config: Explicit project config. Defaults to ``./buckclips.toml`` if present.
        overrides: Highest-precedence nested values (e.g. from CLI flags).
        user_config: User config path; defaults to the platform config dir.
        environ: Environment to read; defaults to ``os.environ``.
        load_dotenv_file: Load ``./.env`` into the process environment first.

    Returns:
        Validated settings.

    Raises:
        FileNotFoundError: ``project_config`` was given but doesn't exist.
        pydantic.ValidationError: A layer contains an invalid or unknown setting.
    """
    if load_dotenv_file:
        # override=False: real environment variables beat .env entries
        load_dotenv(Path.cwd() / ".env", override=False)
    env = os.environ if environ is None else environ

    data = _read_defaults()
    user_path = user_config or default_user_config_path()
    if user_path.is_file():
        data = deep_merge(data, _read_toml(user_path))
    if project_config is not None:
        if not project_config.is_file():
            raise FileNotFoundError(f"config file not found: {project_config}")
        data = deep_merge(data, _read_toml(project_config))
    elif (Path.cwd() / "buckclips.toml").is_file():
        data = deep_merge(data, _read_toml(Path.cwd() / "buckclips.toml"))
    data = deep_merge(data, env_overrides(env))
    if overrides:
        data = deep_merge(data, overrides)
    return Settings.model_validate(data)
