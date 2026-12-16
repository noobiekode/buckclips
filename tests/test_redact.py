"""API keys never reach logs, artifacts, the call log or CLI errors."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import litellm
import pytest
import typer
from pydantic import BaseModel
from typer.testing import CliRunner

from buckclips.config import Settings, load_settings
from buckclips.doctor import libass_fix
from buckclips.pipeline.io import write_json_atomic
from buckclips.providers import LLM, CostMeter, ProviderError
from buckclips.providers import llm as llm_mod
from buckclips.redact import REDACTED, install_log_redaction, redact, secret_values

FAKE_KEY = "sk-ant-api03-FAKEfakeFAKEfake0123456789abcdefXYZ"


@pytest.fixture
def secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "tok-0123456789")


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)


def test_redacts_env_secrets_and_key_shapes(secret_env: None) -> None:
    assert FAKE_KEY in secret_values()
    text = f"auth failed for {FAKE_KEY} and tok-0123456789"
    assert redact(text) == f"auth failed for {REDACTED} and {REDACTED}"
    # Key-shaped tokens are removed even when not in the environment.
    assert "sk-proj-" not in redact("bad key sk-proj-abcdefghijklmnopqrstuvwxyz012345")
    assert "gsk_" not in redact("gsk_ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    assert redact("Authorization: Bearer abcdefghijklmnop1234") == f"Authorization: {REDACTED}"


def test_partial_key_is_still_redacted() -> None:
    # A provider quoting the first part of a key, or truncation cutting it.
    assert "FAKEfake" not in redact(f"Incorrect API key provided: {FAKE_KEY[:24]}")


def test_ordinary_text_is_untouched(secret_env: None) -> None:
    text = "skill issue at 1:23, risk-taking play, bearer of bad news"
    assert redact(text) == text


def test_artifact_writes_are_redacted(secret_env: None, tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    write_json_atomic(path, {"error": f"401 for key {FAKE_KEY}"})
    assert FAKE_KEY not in path.read_text()
    assert REDACTED in path.read_text()


def test_log_records_are_redacted(secret_env: None, caplog: pytest.LogCaptureFixture) -> None:
    install_log_redaction()
    log = logging.getLogger("LiteLLM")
    with caplog.at_level(logging.WARNING):
        log.warning("request failed: key=%s", FAKE_KEY)
        try:
            raise RuntimeError(f"boom {FAKE_KEY}")
        except RuntimeError:
            log.exception("call failed")
    assert FAKE_KEY not in caplog.text
    assert REDACTED in caplog.text


def test_provider_error_with_key_never_persists(
    secret_env: None, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm_mod, "provider_ready", lambda model, *_: (True, []))

    def completion(**_: Any) -> Any:
        raise litellm.AuthenticationError(  # type: ignore[attr-defined]
            message=f"invalid x-api-key: {FAKE_KEY}", llm_provider="anthropic", model="m"
        )

    monkeypatch.setattr(litellm, "completion", completion)
    log_path = tmp_path / "llm_calls.jsonl"
    llm = LLM(settings, CostMeter(settings, log_path))

    class Out(BaseModel):
        value: int

    with pytest.raises(ProviderError) as info:
        llm.complete_json("bulk", stage="t", system="s", user="u", schema=Out)
    assert FAKE_KEY not in str(info.value)
    logged = log_path.read_text()
    assert FAKE_KEY not in logged and json.loads(logged)["status"] == "error"


def test_libass_fix_is_exact_per_platform(settings: Settings) -> None:
    assert libass_fix(settings, "darwin").startswith("brew install ffmpeg-full")
    assert "Gyan.FFmpeg" in libass_fix(settings, "win32")
    assert "apt install ffmpeg" in libass_fix(settings, "linux")
    settings.paths.ffmpeg = Path("/usr/bin/ffmpeg")
    assert "pinned" in libass_fix(settings, "darwin")


def test_run_flags_override_cost_cap_and_height(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import buckclips_cli.main as cli

    monkeypatch.chdir(tmp_path)
    seen: list[Settings] = []

    def fake_open_source(source: str, settings: Settings, **_: Any) -> Any:
        seen.append(settings)
        raise typer.Exit(0)

    # The CLI opens projects through buckclips.actions (shared with the server).
    monkeypatch.setattr("buckclips.actions.open_source", fake_open_source)
    result = CliRunner().invoke(
        cli.app,
        ["run", "x.mp4", "--yes", "--max-cost", "0.25", "--max-height", "720", "--language", "HI"],
    )
    assert result.exit_code == 0, result.output
    s = seen[0]
    assert s.cost.max_usd_per_run == 0.25
    assert s.ingest.max_height == 720 and s.render.max_height == 720
    assert s.transcribe.language == "hi"
