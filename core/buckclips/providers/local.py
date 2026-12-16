"""Free AI on the user's own computer: Ollama, LM Studio or any OpenAI-compatible server.

A role uses a local model when its model string starts with one of
:data:`LOCAL_PREFIXES` (LiteLLM's names for these servers). Local models cost
nothing, so the cost meter prices them at zero, and "ready" means the server
answers rather than a key being set. See docs/providers.md#free-local-ai.
"""

from __future__ import annotations

import copy
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Literal

from buckclips.config import Settings

Kind = Literal["ollama", "openai"]

# LiteLLM provider prefixes for servers that run on the user's own hardware.
LOCAL_PREFIXES: dict[str, Kind] = {
    "ollama_chat/": "ollama",
    "ollama/": "ollama",
    "lm_studio/": "openai",
    "hosted_vllm/": "openai",
}
OLLAMA_BASE = "http://localhost:11434"
OPENAI_BASE = "http://localhost:1234/v1"  # LM Studio's usual address
# Model families that can look at pictures (for the vision role), when the server
# doesn't say. Ollama reports it itself ("capabilities": ["vision"]).
VISION_HINTS = ("llava", "vision", "-vl", "vl:", "gemma3", "minicpm-v", "moondream",
                "bakllava", "llama4", "mistral-small3")  # fmt: skip

_REACH_TTL_S = 15.0
_reach_cache: dict[str, tuple[float, str | None]] = {}


def kind_of(model: str) -> Kind | None:
    """``"ollama"`` or ``"openai"`` for a local model string, else None."""
    for prefix, kind in LOCAL_PREFIXES.items():
        if model.startswith(prefix):
            return kind
    return None


def is_local(model: str) -> bool:
    return kind_of(model) is not None


def base_url(kind: Kind, settings: Settings | None = None) -> str:
    """The server address for ``kind``: the setting (when it is for this kind of server),
    then OLLAMA_API_BASE, then the usual."""
    local = settings.local if settings else None
    # An address saved for one kind of server must not redirect the other kind.
    configured = local.api_base.strip() if local and local.api_base_kind in ("", kind) else ""
    if configured:
        return configured.rstrip("/")
    if kind == "ollama":
        return (os.environ.get("OLLAMA_API_BASE") or OLLAMA_BASE).rstrip("/")
    return OPENAI_BASE


def _key(kind: Kind) -> str | None:
    """The key an OpenAI-compatible server may ask for (``LOCAL_LLM_API_KEY``, as
    :func:`call_options` sends on completions). Ollama has none."""
    return (os.environ.get("LOCAL_LLM_API_KEY") or None) if kind == "openai" else None


def _get(
    url: str, timeout: float, body: dict[str, Any] | None = None, *, key: str | None = None
) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # the user's own server
        return json.loads(resp.read().decode() or "null")


def _list_url(kind: Kind, base: str) -> str:
    return f"{base}/api/tags" if kind == "ollama" else f"{base}/models"


def problem(kind: Kind, base: str, *, timeout: float = 1.5) -> str | None:
    """Why the server at ``base`` can't be used, or None when it answers.

    Cached for a few seconds: settings pages and runs ask often.
    """
    key = f"{kind} {base}"
    hit = _reach_cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _REACH_TTL_S:
        return hit[1]
    name = "Ollama" if kind == "ollama" else "the local model server"
    try:
        _get(_list_url(kind, base), timeout, key=_key(kind))
        result = None
    except (urllib.error.URLError, OSError, ValueError):
        result = f"{name} isn't answering at {base}"
    _reach_cache[key] = (now, result)
    return result


@dataclass(frozen=True)
class LocalModel:
    id: str  # the LiteLLM model string to use, e.g. "ollama_chat/llama3.2"
    name: str  # as the server calls it
    size_gb: float | None
    vision: bool


def _looks_vision(name: str) -> bool:
    low = name.lower()
    return any(h in low for h in VISION_HINTS)


def list_models(kind: Kind, base: str, *, prefix: str | None = None,
                timeout: float = 4.0) -> list[LocalModel]:  # fmt: skip
    """The models the server has, for the Settings page.

    Raises:
        OSError: The server didn't answer (``urllib.error.URLError`` included).
    """
    if kind == "ollama":
        tags = _get(f"{base}/api/tags", timeout) or {}
        out = []
        for m in tags.get("models", []):
            name = str(m.get("name") or m.get("model") or "")
            if not name:
                continue
            vision = _looks_vision(name)
            try:  # newer Ollama says what a model can do
                caps = (_get(f"{base}/api/show", timeout, {"model": name}) or {}).get(
                    "capabilities"
                )
                if isinstance(caps, list):
                    vision = "vision" in caps
            except (OSError, ValueError):
                pass
            size = m.get("size")
            out.append(LocalModel(f"{prefix or 'ollama_chat/'}{name}", name,
                                  round(size / 1e9, 1) if size else None, vision))  # fmt: skip
        return out
    data = _get(f"{base}/models", timeout, key=_key(kind)) or {}
    return [
        LocalModel(f"{prefix or 'lm_studio/'}{m['id']}", str(m["id"]), None, _looks_vision(m["id"]))
        for m in data.get("data", [])
        if m.get("id")
    ]


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """A copy of a JSON Schema in which a model must fill every field.

    Ollama enforces the schema while generating. With optional fields a small model
    tends to leave them out or empty (no reason, no hook), so every property becomes
    required and plain text fields that default to "" must be non-empty. Fields
    that may be null stay nullable.
    """
    out = copy.deepcopy(schema)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            props = node.get("properties")
            if node.get("type") == "object" and isinstance(props, dict):
                node["required"] = list(props)
                for prop in props.values():
                    if prop.get("type") == "string" and prop.get("default") == "":
                        prop.setdefault("minLength", 1)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(out)
    return out


def call_options(
    model: str, settings: Settings, schema: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Extra ``litellm.completion`` arguments for a local model (empty for others).

    With ``schema`` (a JSON Schema), Ollama is made to answer in exactly that shape
    (:func:`strict_schema`). Plain JSON mode let small models reply ``{}`` or echo
    the schema back, which failed whole batches.
    """
    kind = kind_of(model)
    if kind is None:
        return {}
    opts: dict[str, Any] = {
        "api_base": base_url(kind, settings),
        "timeout": settings.local.timeout_s,
    }
    if kind == "ollama":
        # JSON mode keeps small models from wrapping the object in prose, and the
        # bigger window keeps long prompts from being cut off silently.
        opts["response_format"] = (
            {
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": strict_schema(schema)},
            }
            if schema
            else {"type": "json_object"}
        )
        opts["num_ctx"] = settings.local.context_tokens
    else:
        opts["api_key"] = os.environ.get("LOCAL_LLM_API_KEY") or "local"
    return opts
