from pathlib import Path

import pytest
from typer.testing import CliRunner

from buckclips.config import load_settings
from buckclips.doctor import CheckStatus, check_api_keys
from buckclips_cli.main import app


def test_api_key_check_never_shows_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)
    present = check_api_keys(settings, {"ANTHROPIC_API_KEY": "sk-secret-value"})
    assert all(c.status is CheckStatus.OK for c in present)
    assert all("sk-secret" not in c.detail for c in present)
    missing = check_api_keys(settings, {})
    assert missing[0].status is CheckStatus.WARN
    assert missing[0].fix and ".env" in missing[0].fix


def test_config_show_outputs_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["config", "show"])
    assert result.exit_code == 0, result.output
    assert '"download_mode"' in result.stdout


def test_invalid_config_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "buckclips.toml").write_text("[render]\nbogus = 1\n")
    result = CliRunner().invoke(app, ["config", "show"])
    assert result.exit_code == 2
