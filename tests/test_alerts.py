"""Alerts: Discord, Telegram and webhook messages when clips are ready (ADR 0035)."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient

from buckclips import alerts, apikeys
from buckclips.alerts import Alert, ClipLine
from buckclips.redact import redact
from buckclips_server import create_app
from buckclips_server.app import job_alert
from buckclips_server.jobs import Job

DISCORD = "https://discord.com/api/webhooks/123456789012/abcdefghijklmnopqrstuvwxyz_ABCDEF"
TOKEN = "123456789:AAH-abcdefghijklmnopqrstuvwxyz012345"
BASE = "http://127.0.0.1:8765"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no ./.env from the checkout
    for name in alerts.ALL_VARS:
        monkeypatch.delenv(name, raising=False)


class Catcher(BaseHTTPRequestHandler):
    """A webhook receiver: keeps every request it gets."""

    got: ClassVar[list[tuple[str, dict[str, str], bytes]]] = []
    status: ClassVar[int] = 200

    def log_message(self, *_args: Any) -> None:
        pass

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Catcher.got.append((self.path, dict(self.headers), body))
        self.send_response(Catcher.status)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def catcher() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Catcher)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Catcher.got.clear()
    Catcher.status = 200
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


ALERT = Alert("clips_ready", "Ranked grind day 3", "proj-1", 5,
              [ClipLine("No way he hit that", 0.91), ClipLine("The comeback", None)],
              "http://127.0.0.1:8765/project/?id=proj-1")  # fmt: skip


def test_messages_read_well() -> None:
    assert ALERT.headline() == "Clips ready: 5 clips from Ranked grind day 3"
    assert ALERT.lines()[0] == "• No way he hit that (91)" and ALERT.lines()[1] == "• The comeback"
    failed = Alert("run_failed", "Stream", error="YouTube asked to confirm you're not a bot.",
                   hint="Install Deno")  # fmt: skip
    assert failed.headline() == "Clipping failed: Stream" and "Fix: Install Deno" in failed.lines()
    d = alerts.discord_payload(ALERT)
    assert d["embeds"][0]["url"].endswith("proj-1") and d["allowed_mentions"] == {"parse": []}
    assert "No way he hit that" in alerts.telegram_payload(ALERT, "42")["text"]


def test_only_configured_channels_are_used() -> None:
    env = {"BUCKCLIPS_TELEGRAM_BOT_TOKEN": TOKEN}  # no chat id yet
    assert alerts.enabled_channels(env) == []
    env["BUCKCLIPS_TELEGRAM_CHAT_ID"] = "42"
    env["BUCKCLIPS_DISCORD_WEBHOOK_URL"] = DISCORD
    assert alerts.enabled_channels(env) == ["discord", "telegram"]


def test_validation_catches_wrong_values() -> None:
    assert alerts.validate("discord", {"BUCKCLIPS_DISCORD_WEBHOOK_URL": "https://example.com"})
    assert alerts.validate("discord", {"BUCKCLIPS_DISCORD_WEBHOOK_URL": DISCORD}) is None
    bad_token = {"BUCKCLIPS_TELEGRAM_BOT_TOKEN": "nope", "BUCKCLIPS_TELEGRAM_CHAT_ID": "42"}
    assert alerts.validate("telegram", bad_token)
    good = {"BUCKCLIPS_TELEGRAM_BOT_TOKEN": TOKEN, "BUCKCLIPS_TELEGRAM_CHAT_ID": "-100123"}
    assert alerts.validate("telegram", good) is None
    assert alerts.validate("webhook", {"BUCKCLIPS_WEBHOOK_URL": "ftp://x"})


def test_webhook_is_signed_and_failures_are_reported(catcher: str) -> None:
    env = {"BUCKCLIPS_WEBHOOK_URL": f"{catcher}/hook", "BUCKCLIPS_WEBHOOK_SECRET": "s3cret-signing"}
    (d,) = alerts.send(ALERT, environ=env)
    assert d.ok and d.channel == "webhook"
    path, headers, body = Catcher.got[-1]
    assert path == "/hook" and headers["X-Buckclips-Event"] == "clips_ready"
    want = "sha256=" + hmac.new(b"s3cret-signing", body, hashlib.sha256).hexdigest()
    assert headers["X-Buckclips-Signature"] == want
    sent = json.loads(body)
    assert sent["clip_count"] == 5 and sent["clips"][0]["title"] == "No way he hit that"

    Catcher.status = 500
    (d,) = alerts.send(ALERT, environ=env)
    assert not d.ok and "500" in (d.error or "")
    (d,) = alerts.send(ALERT, environ={"BUCKCLIPS_WEBHOOK_URL": "http://127.0.0.1:9/x"})
    assert not d.ok and d.error  # never raises


def test_alert_secrets_never_reach_logs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUCKCLIPS_DISCORD_WEBHOOK_URL", DISCORD)
    assert "abcdefghijklmnop" not in redact(f"posting to {DISCORD} failed")
    assert TOKEN not in redact(f"https://api.telegram.org/bot{TOKEN}/sendMessage: 401")


def _client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(workspace_root=tmp_path / "ws", ui_dir=None, start_jobs=False,
                   user_config=tmp_path / "config.toml", app_url=BASE),
        base_url=BASE,
    )  # fmt: skip


def test_settings_save_test_and_remove_a_channel(tmp_path: Path, catcher: str) -> None:
    c = _client(tmp_path)
    view = c.get("/api/v1/settings/alerts").json()
    assert [ch["id"] for ch in view["channels"]] == ["discord", "telegram", "webhook"]
    assert not any(ch["set"] for ch in view["channels"])

    wrong = {"values": {"BUCKCLIPS_DISCORD_WEBHOOK_URL": "https://example.com"}}
    bad = c.put("/api/v1/settings/alerts/discord", json=wrong)
    assert bad.status_code == 422 and "Webhooks" in bad.json()["detail"]
    assert c.put("/api/v1/settings/alerts/discord",
                 json={"values": {"BUCKCLIPS_WEBHOOK_URL": "x"}}).status_code == 422  # fmt: skip

    values = {"BUCKCLIPS_WEBHOOK_URL": f"{catcher}/n8n",
              "BUCKCLIPS_WEBHOOK_SECRET": "a-long-secret-1234"}  # fmt: skip
    r = c.put("/api/v1/settings/alerts/webhook", json={"values": values})
    assert r.status_code == 200, r.text
    assert "a-long-secret-1234" not in r.text and catcher not in r.text  # never echoed
    hook = next(ch for ch in r.json()["channels"] if ch["id"] == "webhook")
    assert hook["set"] and hook["fields"][0]["source"] == "keychain"

    tested = c.post("/api/v1/settings/alerts/webhook/test").json()
    assert tested == {"ok": True, "error": None}
    assert json.loads(Catcher.got[-1][2])["title"] == "Test from buckclips"
    assert c.post("/api/v1/settings/alerts/discord/test").status_code == 422  # not set up

    gone = c.delete("/api/v1/settings/alerts/webhook").json()
    assert not next(ch for ch in gone["channels"] if ch["id"] == "webhook")["set"]
    assert apikeys.source_of("BUCKCLIPS_WEBHOOK_URL") is None


def test_a_finished_job_becomes_an_alert(tmp_path: Path) -> None:
    c = _client(tmp_path)
    state = c.app.state.buckclips  # type: ignore[attr-defined]
    failed = Job(id="j1", kind="run", params={"source": "https://youtu.be/x"},
                 status="failed", error="YouTube asked to confirm you're not a bot.",
                 hint="Install Deno")  # fmt: skip
    alert = job_alert(state, failed)
    assert alert.event == "run_failed" and alert.title == "https://youtu.be/x"
    assert alert.hint == "Install Deno" and alert.url == BASE
    # A run that made no clips (stopped early) isn't worth a message.
    assert job_alert(state, Job(id="j2", kind="run", params={}, status="done")) is None


def test_hosted_mode_has_no_alert_settings(tmp_path: Path) -> None:
    c = TestClient(
        create_app(workspace_root=tmp_path / "ws", ui_dir=None, start_jobs=False,
                   allow_local_paths=False),
        base_url=BASE,
    )  # fmt: skip
    assert c.get("/api/v1/settings/alerts").status_code == 404
