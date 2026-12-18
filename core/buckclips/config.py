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
    max_duration_min: float = Field(
        ge=0, description="Refuse sources longer than this many minutes (0 = no limit)."
    )
    range_padding_s: float = Field(ge=0, description="Padding around downloaded clip ranges.")
    from_s: float = Field(
        ge=0, description="Only clip the video from this second on (0 = from the start)."
    )
    to_s: float = Field(ge=0, description="Only clip the video up to this second (0 = the end).")
    ranged_part_max: float = Field(
        ge=0,
        le=1,
        description="A part up to this share of a long video is downloaded on its own; a "
        "bigger one comes with the whole low-res video.",
    )
    cookies_from_browser: str | None = Field(
        None, description="Browser to read cookies from (chrome, firefox, safari, …)."
    )
    cookies_file: Path | None = Field(None, description="Netscape-format cookies.txt file.")
    proxy: str | None = Field(
        None,
        description="Proxy for downloads only (yt-dlp), e.g. http://user:pass@host:port. "
        "Set it as BUCKCLIPS_INGEST__PROXY so the credentials stay out of files.",
    )


class TranscribeSettings(_Section):
    backend: str = Field(
        description='"auto" (mlx on Apple Silicon, else faster-whisper, else api), '
        '"mlx", "faster-whisper", "api", or a plugin name.'
    )
    language: str = Field(description='ISO 639-1 code to force, or "auto" to detect.')
    chunk_minutes: float = Field(
        gt=0, le=12, description="Chunk length; chunks are checkpointed for resume."
    )
    vad: bool = Field(
        description="Silence non-speech audio before Whisper (needs silero-vad on mlx)."
    )
    language_min_prob: float = Field(
        gt=0,
        le=1,
        description="Auto-detect: probability at which a non-English language counts as "
        "present in a sampled window.",
    )
    language_min_windows: float = Field(
        gt=0,
        le=1,
        description="Auto-detect: share of sampled windows a non-English language must be "
        "present in to win over English.",
    )
    retries: bool | Literal["auto"] = Field(
        description="Retry hard stretches at higher temperatures (a few more words, much "
        'slower on game noise). "auto": on with a GPU or Apple Silicon, off on a CPU; live '
        "clipping always turns it off to keep up."
    )
    mlx_model: str = Field(description="Hugging Face repo of the MLX Whisper model.")
    faster_whisper_model: str = Field(description="faster-whisper model size or path.")
    faster_whisper_device: str = Field(description='"auto", "cuda" or "cpu".')
    faster_whisper_compute_type: str = Field(
        description='"auto" (the fastest the hardware supports: int8 on a CPU), "float16", '
        '"int8", "default", …'
    )
    api_model: str = Field(description="LiteLLM transcription model for the api backend.")

    def forced_language(self) -> str | None:
        return None if self.language == "auto" else self.language


class SignalSettings(_Section):
    hop_s: float = Field(gt=0, le=5, description="Time resolution of every signal series (s).")
    disabled: list[str] = Field(
        default_factory=list, description='Signal names to skip, e.g. ["video.cuts"].'
    )


class ShortClipSettings(_Section):
    count: int | Literal["auto"] = Field(
        description='Shorts to produce; "auto" ≈ one per 10 min (4-15).'
    )
    min_s: float = Field(gt=0, description="Minimum short length (s).")
    max_s: float = Field(gt=0, description="Maximum short length (s).")
    candidate_multiplier: float = Field(
        ge=1, description="Candidates kept per wanted clip, for the LLM to choose from."
    )
    min_gap_s: float = Field(ge=0, description="Minimum distance between two peaks (s).")
    pre_roll_min_s: float = Field(ge=0, description="Always show at least this much build-up.")
    pre_roll_max_s: float = Field(ge=0, description="Never walk back further than this.")
    post_roll_min_s: float = Field(ge=0, description="Always keep this much reaction.")
    post_roll_max_s: float = Field(ge=0, description="Never extend past the peak further.")
    calm_fraction: float = Field(
        gt=0, lt=1, description="Clip edges are where the score drops below this × peak."
    )
    snap_window_s: float = Field(ge=0, description="How far a boundary may move to snap (s).")
    max_overlap: float = Field(ge=0, le=1, description="Max overlap between kept clips.")


class LongClipSettings(_Section):
    count: int | Literal["auto"] = Field(description='Long cuts; "auto" ≈ one per 45 min (1-5).')
    min_s: float = Field(gt=0, description="Minimum long-cut length (s).")
    max_s: float = Field(gt=0, description="Maximum long-cut length (s).")
    static_boundary_s: float = Field(
        gt=0, description="A static screen this long (menu/lobby/BRB) splits segments."
    )


class RankWeights(_Section):
    signal: float = Field(ge=0, description="Weight of the signal score in the final score.")
    llm: float = Field(ge=0, description="Weight of the LLM score.")
    vision: float = Field(ge=0, description="Weight of the vision verdict.")


class RankSettings(_Section):
    enabled: bool = Field(description="Use LLMs to rank candidates (needs an API key).")
    vision: bool = Field(description="Review frames of top candidates with the vision model.")
    batch_size: int = Field(ge=1, le=30, description="Candidates per bulk scoring call.")
    max_tokens_bulk: int = Field(gt=0, description="Output token limit for bulk calls.")
    max_tokens_rank: int = Field(gt=0, description="Output token limit for the rerank call.")
    max_tokens_vision: int = Field(gt=0, description="Output token limit per vision call.")
    weights: RankWeights


class DetectSettings(_Section):
    preset: str = Field(description="Weight preset: default, fps, moba, horror, chatting, …")
    find: str = Field(
        max_length=300,
        description='A moment to look for first, in your words ("when I clutch the 1v4"); '
        "empty = the best moments.",
    )
    weights: dict[str, float] = Field(
        default_factory=dict, description="Per-signal weight overrides on top of the preset."
    )
    baseline_window_s: float = Field(gt=0, description="Rolling baseline for normalisation.")
    z_cap: float = Field(gt=0, description="Robust z-score treated as full strength.")
    agreement_bonus: float = Field(ge=0, description="Bonus per extra agreeing signal.")
    static_penalty: float = Field(ge=0, le=1, description="Score reduction on static screens.")
    smooth_sigma_s: float = Field(ge=0, description="Gaussian smoothing of the fused score.")
    chat_lag_s: float | Literal["auto"] = Field(description="Chat delay; auto = estimate per VOD.")
    chat_lag_min_s: float = Field(ge=0, description="Lower bound for the estimated lag.")
    chat_lag_max_s: float = Field(ge=0, description="Upper bound for the estimated lag.")
    chat_lag_default_s: float = Field(ge=0, description="Lag used when estimation is unsure.")
    chat_lag_min_correlation: float = Field(description="Minimum correlation to trust it.")
    short: ShortClipSettings
    long: LongClipSettings
    rank: RankSettings

    def effective_weights(self) -> dict[str, float]:
        """Preset weights with ``weights`` overrides applied.

        Raises:
            ValueError: Unknown preset name.
        """
        res = resources.files("buckclips.detect").joinpath("presets", f"{self.preset}.toml")
        if not res.is_file():
            raise ValueError(f"unknown detect preset '{self.preset}'")
        preset = tomllib.loads(res.read_text(encoding="utf-8"))
        weights = {str(k): float(v) for k, v in preset.get("weights", {}).items()}
        weights.update(self.weights)
        return weights


class RenderSettings(_Section):
    max_height: int = Field(gt=0, description="Maximum output height.")
    max_fps: float = Field(gt=0, description="Source frame rate is kept up to this cap.")
    encoder: str = Field(description='"auto" or an ffmpeg encoder name such as "libx264".')
    quality: Literal["high", "draft"] = Field(description="Encoder quality preset.")
    short_crop: Literal["auto", "speaker", "motion", "center"] = Field(
        description="9:16 crop for shorts: auto (speaker with people on camera, "
        "else motion), speaker, motion or center."
    )
    short_layout: Literal["auto", "stacked", "inset", "crop", "blur", "split"] = Field(
        description="Shorts layout when there's a facecam (auto = stacked if found); "
        "blur = whole frame over a blurred copy; split = two people in two bands."
    )
    cam_share: float = Field(gt=0.1, lt=0.6, description="Stacked: output height share of cam.")
    cam_position: Literal["top", "bottom", "top_left", "top_right"] = Field(
        description="Cam position: top/bottom (stacked), top/top_left/top_right (inset)."
    )
    cam_shape: Literal["rect", "circle"] = Field(description="Inset cam shape.")
    crop_dead_zone: float = Field(
        ge=0, le=0.5, description="Motion crop holds until the action is this far off-centre."
    )
    crop_max_speed: float = Field(gt=0, description="Fastest motion-crop pan, widths per second.")
    target_lufs: float = Field(le=0, description="Integrated loudness target (LUFS).")
    true_peak_db: float = Field(le=0, description="True-peak ceiling (dBTP).")
    lra: float = Field(gt=0, description="Loudness range target (LU).")


# The caption looks buckclips can draw (buckclips.render.captions.STYLES has one entry
# for each); see docs/captions.md.
CaptionStyleName = Literal[
    "bold", "pop", "boxed", "clean",
    "punch", "loud", "minimal", "social", "neon", "podcast", "highlighter",
]  # fmt: skip


# Apps whose buttons and text captions keep clear of on shorts (ADR 0033);
# buckclips.render.captions.SAFE_ZONES has the covered edges of each.
SafeZoneName = Literal["all", "tiktok", "shorts", "reels", "none"]


class CaptionSettings(_Section):
    enabled: bool = Field(description="Burn captions into rendered clips.")
    style: CaptionStyleName = Field(description="Caption look.")
    script: Literal["auto", "roman", "native"] = Field(
        description="Romanize Indic-script captions (auto/roman) or keep them (native)."
    )
    short_max_words: int = Field(ge=1, description="Most words on screen at once (shorts).")
    short_max_chars: int = Field(ge=4, description="Most characters on screen at once (shorts).")
    long_max_words: int = Field(ge=1, description="Most words on screen at once (long clips).")
    long_max_chars: int = Field(ge=4, description="Most characters at once (long clips).")
    pause_break_s: float = Field(ge=0, description="A pause this long starts a new page.")
    short_position: float = Field(
        ge=0.1,
        le=0.95,
        description="Vertical centre of captions on shorts (fraction); moved into the "
        "safe zone if it falls outside.",
    )
    safe_zone: SafeZoneName = Field(
        description="Keep captions and the hook clear of this platform's buttons and text "
        "on shorts (all = clear of every one)."
    )
    hook_s: float = Field(
        ge=0,
        le=10,
        description="Show the clip's hook line at the top of shorts for this many seconds "
        "(0 = off).",
    )


class PackageSettings(_Section):
    enabled: bool = Field(description="Write titles, descriptions and hashtags.")
    batch_size: int = Field(ge=1, le=20, description="Clips per package-model call.")
    max_hashtags: int = Field(ge=0, le=15, description="Most hashtags per clip.")
    thumbnail: bool = Field(description="Make a thumbnail per clip.")
    thumbnail_text: bool = Field(description="Draw the title on the thumbnail.")


class LiveSettings(_Section):
    segment_s: float = Field(gt=1, le=60, description="Length of recorded segments (s).")
    max_disk_gb: float = Field(gt=0, description="Disk cap for a live recording (GB).")
    reconnect_timeout_s: float = Field(gt=0, description="Give up after this long offline.")
    rtmp_port: int = Field(gt=0, lt=65536, description="OBS mode RTMP port (127.0.0.1).")
    clip_while_live: bool = Field(description="Make clips while recording.")
    fast_path: bool = Field(description="Draft clips from chat/loudness spikes within seconds.")
    trigger_audio_z: float = Field(gt=0, description="Loudness spike needed (robust z).")
    trigger_chat_z: float = Field(gt=0, description="Chat spike needed (robust z).")
    draft_before_s: float = Field(gt=0, description="Draft clip seconds before the moment.")
    draft_after_s: float = Field(gt=0, description="Draft clip seconds after the moment.")
    cooldown_s: float = Field(ge=0, description="Minimum time between two drafts.")
    window_minutes: float = Field(gt=0, description="Smart-path window length (minutes).")
    overlap_s: float = Field(ge=0, description="Overlap with the previous window (s).")
    clips_per_window: int = Field(ge=1, le=10, description="Clips per smart window.")
    max_usd_per_hour: float = Field(ge=0, description="AI spend cap per hour of stream.")
    quality: Literal["high", "draft"] = Field(description="Render quality while live.")
    manual_clip_s: float = Field(gt=5, le=600, description='"Clip that!" length (s).')


class ChatSettings(_Section):
    experimental_fetchers: bool = Field(
        description="Enable undocumented Twitch/Kick chat fetchers (ADR 0008)."
    )


class ModelRoles(_Section):
    bulk: str = Field(description="LiteLLM model for bulk window scoring.")
    rank: str = Field(description="LiteLLM model for final comparative ranking.")
    vision: str = Field(description="LiteLLM model (with vision) for frame review.")
    package: str = Field(description="LiteLLM model for titles, captions and hashtags.")


class LocalAISettings(_Section):
    api_base: str = Field(
        description="Server for local models (roles set to ollama_chat/, lm_studio/ or "
        "hosted_vllm/ models). Empty: Ollama at http://localhost:11434, LM Studio at "
        "http://localhost:1234/v1, or OLLAMA_API_BASE when set."
    )
    api_base_kind: Literal["", "ollama", "openai"] = Field(
        description="Which kind of server api_base is: ollama, or openai (LM Studio and "
        "other OpenAI-compatible servers). Other kinds keep their usual address. Empty: "
        "api_base applies to whichever local server the roles use."
    )
    context_tokens: int = Field(
        ge=2048, le=262144,
        description="Context window asked of Ollama models (its own default is too small "
        "for buckclips' prompts).",
    )  # fmt: skip
    timeout_s: float = Field(gt=0, description="Longest wait for one local model reply.")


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
    detect: DetectSettings
    render: RenderSettings
    captions: CaptionSettings
    package: PackageSettings
    live: LiveSettings
    chat: ChatSettings
    models: ModelRoles
    local: LocalAISettings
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
