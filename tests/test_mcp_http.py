"""MCP over HTTP on the local server (`buckclips serve --mcp`) and the new MCP tools."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_server import BASE, _project

from buckclips_server import create_app

MCP_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)  # no ./.env or ./buckclips.toml from the checkout
    path = tmp_path / "projects"
    path.mkdir()
    return path


def _rpc(c: TestClient, method: str, params: dict[str, Any], rid: int, **headers: str) -> Any:
    body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
    r = c.post("/mcp", json=body, headers={**MCP_HEADERS, **headers})
    assert r.status_code == 200, r.text
    # Streamable HTTP answers as JSON or as one server-sent event.
    text = r.text.strip()
    if r.headers["content-type"].startswith("text/event-stream"):
        text = next(ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:"))
    return json.loads(text), r.headers.get("mcp-session-id")


def _session(c: TestClient) -> dict[str, str]:
    init, sid = _rpc(
        c,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
        1,
    )
    assert init["result"]["serverInfo"]["name"] == "buckclips"
    headers = {"mcp-session-id": sid} if sid else {}
    c.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={**MCP_HEADERS, **headers},
    )
    return headers


def test_mcp_over_http_lists_tools_and_projects(root: Path) -> None:
    _project(root)
    app = create_app(workspace_root=root, ui_dir=None, start_jobs=False, mcp_http=True)
    with TestClient(app, base_url=BASE) as c:
        headers = _session(c)
        tools, _ = _rpc(c, "tools/list", {}, 2, **headers)
        names = {t["name"] for t in tools["result"]["tools"]}
        assert {"make_clips", "get_clips", "check_setup", "export_clip", "delete_project"} <= names
        listed, _ = _rpc(c, "tools/call", {"name": "list_projects", "arguments": {}}, 3, **headers)
        assert "demo-1234" in json.dumps(listed["result"])
        assert c.get("/api/v1/health").json()["features"]["mcp_http"] is True


def test_mcp_http_is_off_by_default_and_guarded(root: Path) -> None:
    off = create_app(workspace_root=root, ui_dir=None, start_jobs=False)
    with TestClient(off, base_url=BASE) as c:
        assert c.post("/mcp", json={}, headers=MCP_HEADERS).status_code in (404, 405)
    on = create_app(workspace_root=root, ui_dir=None, start_jobs=False, mcp_http=True)
    with TestClient(on, base_url=BASE) as c:
        # A web page the user has open can't drive the agent tools.
        r = c.post("/mcp", json={}, headers={**MCP_HEADERS, "origin": "https://evil.example"})
        assert r.status_code == 403
        r = c.post("/mcp", json={}, headers={**MCP_HEADERS, "host": "evil.example"})
        assert r.status_code == 403


def test_mcp_http_needs_the_local_server(root: Path) -> None:
    with pytest.raises(ValueError):
        create_app(
            workspace_root=root, ui_dir=None, start_jobs=False, mcp_http=True,
            allow_local_paths=False,
        )  # fmt: skip


def test_agents_endpoint_gives_a_working_stdio_command(root: Path) -> None:
    app = create_app(workspace_root=root, ui_dir=None, start_jobs=False)
    with TestClient(app, base_url=BASE) as c:
        info = c.get("/api/v1/agents").json()
    assert info["stdio"]["args"] == ["-m", "buckclips_cli", "mcp"]
    assert info["stdio"]["env"]["BUCKCLIPS_PATHS__WORKSPACE_ROOT"] == str(root.resolve())
    assert info["http"] == {"enabled": False, "url": f"{BASE}/mcp"}


def test_export_and_delete_tools(root: Path, tmp_path: Path) -> None:
    from buckclips_server.mcp_server import Clipper, build_mcp

    _project(root)
    server = build_mcp(clipper=Clipper(root=root))

    def call(name: str, args: dict[str, Any]) -> str:
        return json.dumps(asyncio.run(server.call_tool(name, args)), default=str)

    out = tmp_path / "exported"
    got = call("export_clip", {"project": "demo-1234", "clip": "s01", "folder": str(out)})
    assert (out / "demo-1234-s01.mp4").is_file() and (out / "demo-1234-s01.txt").is_file()
    assert "demo-1234-s01.mp4" in got
    with pytest.raises(Exception) as refused:
        asyncio.run(server.call_tool("delete_project", {"project": "demo-1234"}))
    assert "confirm" in str(refused.value.__cause__ or refused.value)
    assert (root / "demo-1234").is_dir()
    call("delete_project", {"project": "demo-1234", "confirm": True})
    assert not (root / "demo-1234").exists()


def test_agents_test_connects_over_stdio_like_an_agent(root: Path) -> None:
    """Settings → AI agents → Test starts the snippet's command and lists the tools."""
    app = create_app(workspace_root=root, ui_dir=None, start_jobs=False)
    with TestClient(app, base_url=BASE) as c:
        r = c.post("/api/v1/agents/test", json={"transport": "stdio"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"], out["error"]
    assert {"make_clips", "list_projects", "check_setup"} <= set(out["tools"])
    assert out["seconds"] >= 0


def test_agent_check_reports_a_broken_command() -> None:
    from buckclips_server.agent_check import check

    stdio = {"command": "/no/such/python", "args": ["-m", "buckclips_cli", "mcp"], "env": {}}
    out = asyncio.run(check("stdio", stdio, "", timeout=10))
    assert not out["ok"] and out["tools"] == []
    assert out["error"]


def test_agents_test_over_http_needs_mcp_on(root: Path) -> None:
    app = create_app(workspace_root=root, ui_dir=None, start_jobs=False)
    with TestClient(app, base_url=BASE) as c:
        r = c.post("/api/v1/agents/test", json={"transport": "http"})
    assert r.status_code == 409


def test_mcp_http_needs_the_launch_token_too(root: Path) -> None:
    token = "k" * 40
    app = create_app(
        workspace_root=root, ui_dir=None, start_jobs=False, mcp_http=True, launch_token=token
    )
    with TestClient(app, base_url=BASE) as c:
        assert c.post("/mcp", json={}, headers=MCP_HEADERS).status_code == 401
        c.headers["authorization"] = f"Bearer {token}"
        headers = _session(c)
        tools, _ = _rpc(c, "tools/list", {}, 2, **headers)
        assert any(t["name"] == "make_clips" for t in tools["result"]["tools"])
