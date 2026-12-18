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


def test_caption_font_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import buckclips.render.captions as captions
    from buckclips.config import load_settings
    from buckclips.doctor import CheckStatus, check_caption_font, check_face_model
    from buckclips.media import find_tools

    settings = load_settings(user_config=tmp_path / "x", environ={}, load_dotenv_file=False)
    if find_tools().has_libass:
        assert check_caption_font(settings).status is CheckStatus.OK
    assert check_face_model().status is CheckStatus.OK
    monkeypatch.setattr(captions, "fonts_dir", lambda: tmp_path)  # fonts missing
    assert check_caption_font(settings).status is CheckStatus.FAIL


def test_old_ytdlp_is_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    from buckclips import doctor

    monkeypatch.setattr("importlib.metadata.version", lambda dist: "2026.10.26")
    assert doctor.check_ytdlp(date(2026, 11, 20)).status is doctor.CheckStatus.OK
    old = doctor.check_ytdlp(date(2026, 12, 16))
    assert old.status is doctor.CheckStatus.WARN and "51 days old" in old.detail


def _missing_key_fix(monkeypatch: pytest.MonkeyPatch, keychain: bool) -> str:
    from buckclips.config import load_settings
    from buckclips.doctor import check_api_keys

    monkeypatch.setattr("buckclips.apikeys.keychain_available", lambda: keychain)
    settings = load_settings(
        overrides={"models": {"bulk": "anthropic/claude-haiku-5-5"}},
        user_config=Path("/nonexistent"),
        environ={},
        load_dotenv_file=False,
    )
    missing = [c for c in check_api_keys(settings, environ={}) if c.name == "API key (anthropic)"]
    assert missing and missing[0].fix is not None
    return missing[0].fix


def test_missing_key_hint_offers_free_local_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    fix = _missing_key_fix(monkeypatch, keychain=True)
    assert "Settings → API keys" in fix and "Free local AI" in fix


def test_missing_key_hint_without_a_keychain_points_at_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Docker: the web app can't save keys, so don't send people there.
    fix = _missing_key_fix(monkeypatch, keychain=False)
    assert "Settings → API keys" not in fix
    assert ".env" in fix and "docker-compose.yml" in fix
