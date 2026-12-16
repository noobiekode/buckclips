"""Provider API keys saved from the UI, kept in the operating system's keychain.

Keys never go into a file: on macOS they live in the login Keychain, on Windows
in the Credential Manager and on Linux in the Secret Service. LiteLLM reads keys
from environment variables, so :func:`load_into_environ` copies saved keys into
``os.environ`` (in memory only) for this process and the jobs it starts.

A real environment variable (or ``.env``) always wins over a saved key, so
existing setups keep working. Where no keychain exists (a Docker container, a
headless server) saving fails with :class:`KeyStoreUnavailableError` and keys
come from environment variables only.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from types import ModuleType
from typing import Literal

SERVICE = "buckclips"


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    env: str
    #: Where to create a key.
    url: str
    #: The model each role uses when this provider is picked as a whole.
    preset: dict[str, str] | None


PROVIDERS: tuple[Provider, ...] = (
    Provider(
        "anthropic",
        "Anthropic (Claude)",
        "ANTHROPIC_API_KEY",
        "https://console.anthropic.com/settings/keys",
        {
            "bulk": "anthropic/claude-haiku-5-5",
            "rank": "anthropic/claude-sonnet-5-5",
            "vision": "anthropic/claude-sonnet-5-5",
            "package": "anthropic/claude-haiku-5-5",
        },
    ),
    Provider(
        "gemini",
        "Google Gemini",
        "GEMINI_API_KEY",
        "https://aistudio.google.com/apikey",
        {
            "bulk": "gemini/gemini-flash-latest",
            "rank": "gemini/gemini-pro-latest",
            "vision": "gemini/gemini-pro-latest",
            "package": "gemini/gemini-flash-latest",
        },
    ),
    Provider("openai", "OpenAI", "OPENAI_API_KEY", "https://platform.openai.com/api-keys", None),
    Provider("openrouter", "OpenRouter", "OPENROUTER_API_KEY", "https://openrouter.ai/keys", None),
    # Groq: fast, cheap hosted transcription (transcribe.api_model) and models.
    Provider("groq", "Groq", "GROQ_API_KEY", "https://console.groq.com/keys", None),
    Provider("xai", "xAI (Grok)", "XAI_API_KEY", "https://console.x.ai", None),
    Provider(
        "deepseek", "DeepSeek", "DEEPSEEK_API_KEY", "https://platform.deepseek.com/api_keys", None
    ),
    Provider("mistral", "Mistral", "MISTRAL_API_KEY", "https://console.mistral.ai/api-keys", None),
)

Source = Literal["keychain", "environment"]


class KeyStoreUnavailableError(RuntimeError):
    """No usable keychain on this machine."""


def provider(provider_id: str) -> Provider:
    for p in PROVIDERS:
        if p.id == provider_id:
            return p
    raise KeyError(provider_id)


#: Environment variables this module set from the keychain, so a saved key is
#: told apart from one the user exported themselves.
_from_keychain: set[str] = set()
_loaded = False


def _keyring() -> ModuleType:
    try:
        import keyring
        from keyring.backends import fail
    except ImportError as exc:  # pragma: no cover - keyring is a dependency
        raise KeyStoreUnavailableError("the keyring package is not installed") from exc
    backend = keyring.get_keyring()
    if isinstance(backend, fail.Keyring):
        raise KeyStoreUnavailableError(
            "no system keychain here; set the key as an environment variable instead"
        )
    return keyring


def _read(env: str) -> str | None:
    try:
        value: str | None = _keyring().get_password(SERVICE, env)
        return value
    except KeyStoreUnavailableError:
        return None
    except Exception:  # a locked or broken keychain must not stop the app
        return None


def _extra_names() -> tuple[str, ...]:
    """Other secrets kept the same way: alert channels (``buckclips.alerts``)."""
    from buckclips.alerts import ALL_VARS

    return ALL_VARS


def load_into_environ(*, force: bool = False) -> None:
    """Copy saved keys into ``os.environ`` (once per process unless ``force``)."""
    global _loaded
    if _loaded and not force:
        return
    _loaded = True
    for env in [p.env for p in PROVIDERS] + list(_extra_names()):
        if os.environ.get(env, "").strip() and env not in _from_keychain:
            continue  # the user's own environment wins
        value = _read(env)
        if value:
            os.environ[env] = value
            _from_keychain.add(env)


def save_secret(env: str, value: str) -> None:
    """Save one of the extra secrets (:func:`_extra_names`) and use it from now on."""
    if env not in _extra_names():
        raise KeyError(env)
    value = value.strip()
    if not value:
        raise ValueError("empty value")
    _keyring().set_password(SERVICE, env, value)
    if not os.environ.get(env, "").strip() or env in _from_keychain:
        os.environ[env] = value
        _from_keychain.add(env)


def remove_secret(env: str) -> None:
    """Delete a saved extra secret (one from the environment is left alone)."""
    if env not in _extra_names():
        raise KeyError(env)
    kr = _keyring()
    with contextlib.suppress(kr.errors.PasswordDeleteError):
        kr.delete_password(SERVICE, env)
    if env in _from_keychain:
        os.environ.pop(env, None)
        _from_keychain.discard(env)


def source_of(env: str) -> Source | None:
    """Where a set variable came from, or None when it isn't set."""
    if not os.environ.get(env, "").strip():
        return None
    return "keychain" if env in _from_keychain else "environment"


def save(provider_id: str, value: str) -> None:
    """Save a key to the keychain and use it in this process from now on."""
    p = provider(provider_id)
    value = value.strip()
    if not value:
        raise ValueError("empty key")
    _keyring().set_password(SERVICE, p.env, value)
    if not os.environ.get(p.env, "").strip() or p.env in _from_keychain:
        os.environ[p.env] = value
        _from_keychain.add(p.env)


def remove(provider_id: str) -> None:
    """Delete a saved key (a key from the environment is left alone)."""
    p = provider(provider_id)
    kr = _keyring()
    with contextlib.suppress(kr.errors.PasswordDeleteError):
        kr.delete_password(SERVICE, p.env)
    if p.env in _from_keychain:
        os.environ.pop(p.env, None)
        _from_keychain.discard(p.env)


def status() -> list[dict[str, object]]:
    """Each provider, whether it has a key, where from, and its last 4 characters."""
    out: list[dict[str, object]] = []
    for p in PROVIDERS:
        value = os.environ.get(p.env, "").strip()
        source: Source | None = None
        if value:
            source = "keychain" if p.env in _from_keychain else "environment"
        out.append(
            {
                "id": p.id,
                "name": p.name,
                "env": p.env,
                "url": p.url,
                "set": bool(value),
                "source": source,
                "hint": value[-4:] if len(value) >= 12 else None,
                "preset": p.preset,
            }
        )
    return out


def keychain_available() -> bool:
    try:
        _keyring()
    except KeyStoreUnavailableError:
        return False
    return True
