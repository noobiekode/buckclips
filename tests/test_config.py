from pathlib import Path

import pytest
from pydantic import ValidationError

from buckclips.config import deep_merge, env_overrides, load_settings


def test_defaults_load_without_any_user_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    s = load_settings(user_config=tmp_path / "nope.toml", environ={}, load_dotenv_file=False)
    assert s.ingest.download_mode == "auto"
    assert s.models.bulk  # model names come from defaults.toml, not code
    assert s.cost.max_usd_per_run > 0
    assert s.models.rank in s.pricing


def test_layer_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    user = tmp_path / "user.toml"
    user.write_text('[render]\nmax_fps = 30\nencoder = "libx264"\n')
    project = tmp_path / "project.toml"
    project.write_text("[render]\nmax_fps = 48\n")
    s = load_settings(
        project,
        overrides={"cost": {"max_usd_per_run": 0}},
        user_config=user,
        environ={"BUCKCLIPS_RENDER__MAX_HEIGHT": "720"},
        load_dotenv_file=False,
    )
    assert s.render.max_fps == 48  # project beats user
    assert s.render.encoder == "libx264"  # user beats defaults
    assert s.render.max_height == 720  # env beats files
    assert s.cost.max_usd_per_run == 0  # overrides beat env


def test_unknown_key_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    bad = tmp_path / "bad.toml"
    bad.write_text("[render]\nmax_fsp = 30\n")
    with pytest.raises(ValidationError):
        load_settings(bad, user_config=tmp_path / "x", environ={}, load_dotenv_file=False)


def test_env_overrides_parse_nested_and_json() -> None:
    env = {
        "BUCKCLIPS_MODELS__RANK": "openai/gpt-x",
        "BUCKCLIPS_COST__MAX_USD_PER_RUN": "2.5",
        "BUCKCLIPS_CHAT__EXPERIMENTAL_FETCHERS": "true",
        "BUCKCLIPS_EMPTY__VALUE": "",
        "UNRELATED": "1",
    }
    assert env_overrides(env) == {
        "models": {"rank": "openai/gpt-x"},
        "cost": {"max_usd_per_run": 2.5},
        "chat": {"experimental_fetchers": True},
    }


def test_deep_merge_does_not_mutate_inputs() -> None:
    base = {"a": {"b": 1, "c": 2}}
    merged = deep_merge(base, {"a": {"b": 9}})
    assert merged == {"a": {"b": 9, "c": 2}}
    assert base == {"a": {"b": 1, "c": 2}}


def test_missing_explicit_config_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_settings(tmp_path / "nope.toml", environ={}, load_dotenv_file=False)
