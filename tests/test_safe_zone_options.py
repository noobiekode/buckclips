"""Choosing the safe zone from the app, the API, MCP and the CLI (ADR 0033)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from buckclips.actions import run_overrides
from buckclips.autopilot import OPTION_KEYS
from buckclips.render.captions import SAFE_ZONES
from buckclips_server import create_app

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    monkeypatch.chdir(tmp_path)  # no ./buckclips.toml from the checkout
    user = tmp_path / "config.toml"
    user.write_text('# mine\n[captions]\nstyle = "neon"\n')
    app = create_app(
        workspace_root=tmp_path / "ws", ui_dir=None, start_jobs=False, user_config=user
    )
    return TestClient(app, base_url=BASE), user


def test_run_overrides_set_the_safe_zone() -> None:
    assert run_overrides(safe_zone="tiktok") == {"captions": {"safe_zone": "tiktok"}}
    both = run_overrides(caption_style="punch", safe_zone="none")
    assert both == {"captions": {"style": "punch", "safe_zone": "none"}}
    with pytest.raises(ValueError, match="safe zone must be one of"):
        run_overrides(safe_zone="snapchat")
    assert "safe_zone" in OPTION_KEYS  # Autopilot watches can set it too


def test_settings_show_and_save_the_safe_zone(client: tuple[TestClient, Path]) -> None:
    c, user = client
    view = c.get("/api/v1/settings").json()
    assert view["captions"]["safe_zone"] == "all"
    assert set(view["safe_zones"]) == set(SAFE_ZONES)
    assert view["safe_zones"]["shorts"]["right"] == pytest.approx(SAFE_ZONES["shorts"].right)

    r = c.put("/api/v1/settings/captions", json={"safe_zone": "reels"})
    assert r.status_code == 200, r.text
    saved = tomllib.loads(user.read_text())
    assert saved["captions"] == {"style": "neon", "safe_zone": "reels"}  # other keys kept
    assert "# mine" in user.read_text()
    assert c.get("/api/v1/settings").json()["captions"]["safe_zone"] == "reels"
    assert c.put("/api/v1/settings/captions", json={"safe_zone": "x"}).status_code == 422


def test_run_requests_accept_a_safe_zone(client: tuple[TestClient, Path]) -> None:
    c, _ = client
    bad = c.post("/api/v1/runs", json={"source": "https://example.com/v", "safe_zone": "nope"})
    assert bad.status_code == 422
    assert "safe_zone" in bad.text


def test_mcp_make_clips_takes_a_safe_zone() -> None:
    import asyncio

    from buckclips_server.mcp_server import build_mcp

    tools = {t.name: t for t in asyncio.run(build_mcp().list_tools())}
    props = tools["make_clips"].input_schema["properties"]
    assert "safe_zone" in props
