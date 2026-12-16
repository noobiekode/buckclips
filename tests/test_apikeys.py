"""API keys saved from Settings live in the keychain, never in files."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from buckclips import apikeys
from buckclips_server import create_app


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for p in apikeys.PROVIDERS:
        monkeypatch.delenv(p.env, raising=False)


def test_saved_key_is_used_and_removable(clean_env: None, memory_keychain: Any) -> None:
    apikeys.save("gemini", "  AIza-test-key-123456  ")
    assert memory_keychain.items[("buckclips", "GEMINI_API_KEY")] == "AIza-test-key-123456"
    assert os.environ["GEMINI_API_KEY"] == "AIza-test-key-123456"
    row = next(r for r in apikeys.status() if r["id"] == "gemini")
    assert row["set"] and row["source"] == "keychain" and row["hint"] == "3456"
    apikeys.remove("gemini")
    assert "GEMINI_API_KEY" not in os.environ
    assert not memory_keychain.items


def test_environment_beats_the_keychain(
    clean_env: None, memory_keychain: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory_keychain.items[("buckclips", "ANTHROPIC_API_KEY")] = "sk-ant-saved-000000"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-mine-111111")
    apikeys.load_into_environ(force=True)
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-mine-111111"
    row = next(r for r in apikeys.status() if r["id"] == "anthropic")
    assert row["source"] == "environment"
    apikeys.remove("anthropic")  # removing the saved one keeps the user's own
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-mine-111111"


def test_keychain_keys_load_at_startup(clean_env: None, memory_keychain: Any) -> None:
    memory_keychain.items[("buckclips", "OPENROUTER_API_KEY")] = "sk-or-v1-abcdef123456"
    apikeys.load_into_environ(force=True)
    assert os.environ["OPENROUTER_API_KEY"] == "sk-or-v1-abcdef123456"


def test_settings_api_saves_keys_and_models(clean_env: None, tmp_path: Path) -> None:
    user = tmp_path / "config.toml"
    user.write_text("# my settings\n[render]\nmax_height = 720\n")
    c = TestClient(
        create_app(workspace_root=tmp_path / "ws", ui_dir=None, start_jobs=False, user_config=user),
        base_url="http://127.0.0.1:8765",
    )
    r = c.put("/api/v1/settings/keys/gemini", json={"value": "AIza-test-key-123456"})
    assert r.status_code == 200, r.text
    assert "AIza-test-key-123456" not in r.text  # never echoed back
    assert c.put("/api/v1/settings/keys/nope", json={"value": "x" * 10}).status_code == 404

    assert c.put("/api/v1/settings/models", json={"preset": "gemini"}).status_code == 200
    saved = tomllib.loads(user.read_text())
    assert saved["models"]["rank"] == "gemini/gemini-pro-latest"
    assert saved["render"]["max_height"] == 720 and "# my settings" in user.read_text()

    view = c.get("/api/v1/settings").json()
    assert view["models"]["bulk"]["model"] == "gemini/gemini-flash-latest"
    assert view["models"]["bulk"]["ready"] is True
    assert next(k for k in view["keys"] if k["id"] == "gemini")["set"] is True

    bad = c.put("/api/v1/settings/models", json={"rank": "x; rm -rf /"})
    assert bad.status_code == 422
    assert c.delete("/api/v1/settings/keys/gemini").status_code == 200


def test_hosted_mode_has_no_key_settings(clean_env: None, tmp_path: Path) -> None:
    c = TestClient(
        create_app(workspace_root=tmp_path, ui_dir=None, start_jobs=False, allow_local_paths=False),
        base_url="http://127.0.0.1:8765",
    )
    assert c.get("/api/v1/settings").json()["keys"] is None
    assert c.put("/api/v1/settings/keys/gemini", json={"value": "x" * 20}).status_code == 404


def test_captions_can_be_turned_off_for_a_run() -> None:
    from buckclips.actions import run_overrides

    assert run_overrides(caption_style="none")["captions"] == {"enabled": False}
    assert run_overrides(caption_style="pop")["captions"] == {"style": "pop"}


def test_every_provider_has_a_key_the_doctor_knows() -> None:
    # A key saved in Settings must be the one the doctor and LiteLLM look for.
    from buckclips.doctor import _PROVIDER_KEYS

    for p in apikeys.PROVIDERS:
        assert _PROVIDER_KEYS.get(p.id) == p.env, p.id
    assert {"groq", "xai", "deepseek", "mistral"} <= {p.id for p in apikeys.PROVIDERS}
