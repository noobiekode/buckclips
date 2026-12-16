"""Free local AI (Ollama, LM Studio, …), tested against a small fake Ollama server."""

from __future__ import annotations

import json
import threading
import tomllib
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from buckclips.config import Settings, load_settings
from buckclips.providers import CostMeter
from buckclips.providers import local as local_ai
from buckclips.providers.llm import LLM, provider_ready
from buckclips_server import create_app


class FakeOllama(BaseHTTPRequestHandler):
    """Answers the three Ollama endpoints buckclips uses."""

    chats: ClassVar[list[dict[str, Any]]] = []

    def log_message(self, *_args: Any) -> None:  # keep test output quiet
        pass

    def _send(self, body: Any) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/api/tags":
            self._send({"models": [{"name": "qwen3:8b", "size": 5_200_000_000},
                                   {"name": "gemma3:4b", "size": 3_300_000_000}]})  # fmt: skip
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/api/show":
            caps = (
                ["completion", "vision"] if body["model"].startswith("gemma3") else ["completion"]
            )
            self._send({"capabilities": caps})
        elif self.path == "/api/chat":
            FakeOllama.chats.append(body)
            self._send({
                "model": body["model"], "created_at": "2026-12-17T00:00:00Z", "done": True,
                "done_reason": "stop", "message": {"role": "assistant", "content": '{"ok": true}'},
                "prompt_eval_count": 50, "eval_count": 5,
            })  # fmt: skip
        else:
            self.send_error(404)


@pytest.fixture
def ollama() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    FakeOllama.chats.clear()
    local_ai._reach_cache.clear()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    local_ai._reach_cache.clear()


def _settings(base: str, **models: str) -> Settings:
    return load_settings(
        overrides={"local": {"api_base": base}, "models": models},
        user_config=Path("/nonexistent"), environ={}, load_dotenv_file=False,
    )  # fmt: skip


def test_local_models_are_recognised_and_free(ollama: str) -> None:
    assert local_ai.kind_of("ollama_chat/qwen3:8b") == "ollama"
    assert local_ai.kind_of("lm_studio/qwen") == "openai"
    assert not local_ai.is_local("anthropic/claude-haiku-5-5")
    s = _settings(ollama, bulk="ollama_chat/qwen3:8b")
    meter = CostMeter(s)
    assert meter.cost("ollama_chat/qwen3:8b", 1_000_000, 1_000_000) == 0.0
    assert "ollama_chat/qwen3:8b" not in meter.unpriced_models


def test_ready_means_the_server_answers(ollama: str) -> None:
    assert provider_ready("ollama_chat/qwen3:8b", _settings(ollama)) == (True, [])
    ok, missing = provider_ready("ollama_chat/qwen3:8b", _settings("http://127.0.0.1:9"))
    assert not ok and "isn't answering at http://127.0.0.1:9" in missing[0]


def test_lists_models_with_vision(ollama: str) -> None:
    found = {m.name: m for m in local_ai.list_models("ollama", ollama)}
    assert found["gemma3:4b"].vision and not found["qwen3:8b"].vision
    assert found["qwen3:8b"].id == "ollama_chat/qwen3:8b" and found["qwen3:8b"].size_gb == 5.2


class Ok(BaseModel):
    ok: bool


def test_llm_calls_go_to_the_local_server(ollama: str, tmp_path: Path) -> None:
    s = _settings(ollama, bulk="ollama_chat/qwen3:8b")
    meter = CostMeter(s, tmp_path / "calls.jsonl")
    out = LLM(s, meter).complete_json("bulk", stage="t", system="be brief", user="hi", schema=Ok)
    assert out.ok is True
    sent = FakeOllama.chats[-1]
    assert sent["model"] == "qwen3:8b"
    assert sent["options"]["num_ctx"] == s.local.context_tokens  # not Ollama's small default
    # Ollama is held to the reply's schema, with every field required (small models
    # otherwise answer {} or leave reasons empty).
    assert sent["format"]["required"] == ["ok"]
    assert meter.summary()["by_model"]["ollama_chat/qwen3:8b"]["cost_usd"] == 0.0


def test_settings_api_lists_tests_and_saves_local_models(
    ollama: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("ANTHROPIC_API_KEY", "OLLAMA_API_BASE"):
        monkeypatch.delenv(var, raising=False)
    user = tmp_path / "config.toml"
    c = TestClient(
        create_app(workspace_root=tmp_path / "ws", ui_dir=None, start_jobs=False, user_config=user),
        base_url="http://127.0.0.1:8765",
    )
    listed = c.post("/api/v1/settings/local-models", json={"api_base": ollama}).json()
    assert listed["running"] and {m["name"] for m in listed["models"]} == {"qwen3:8b", "gemma3:4b"}
    down = c.post("/api/v1/settings/local-models", json={"api_base": "http://127.0.0.1:9"})
    assert down.json()["running"] is False and down.json()["problem"]

    test = c.post("/api/v1/settings/local-test",
                  json={"model": "ollama_chat/qwen3:8b", "api_base": ollama}).json()  # fmt: skip
    assert test["ok"] and test["json"], test
    assert c.post("/api/v1/settings/local-test", json={"model": "anthropic/x-1"}).status_code == 422

    r = c.put("/api/v1/settings/models", json={
        "bulk": "ollama_chat/qwen3:8b", "rank": "ollama_chat/qwen3:8b",
        "vision": "ollama_chat/gemma3:4b", "package": "ollama_chat/qwen3:8b", "api_base": ollama,
        "api_base_kind": "ollama",
    })  # fmt: skip
    assert r.status_code == 200, r.text
    saved = tomllib.loads(user.read_text())
    assert (
        saved["local"]["api_base"] == ollama
        and saved["local"]["api_base_kind"] == "ollama"
        and saved["models"]["vision"] == "ollama_chat/gemma3:4b"
    )
    view = c.get("/api/v1/settings").json()
    assert view["llm_ready"] is True and view["models"]["rank"]["local"] is True
    assert view["cost_per_hour_usd"] == 0.0
    assert c.put("/api/v1/settings/models", json={"api_base": "file:///etc"}).status_code == 422


def test_a_saved_address_only_applies_to_its_own_kind_of_server() -> None:
    """Saved for vLLM, the address used to be where Ollama was looked for too."""
    s = load_settings(
        overrides={"local": {"api_base": "http://box:8000/v1", "api_base_kind": "openai"}},
        user_config=Path("/nonexistent"), environ={}, load_dotenv_file=False,
    )  # fmt: skip
    assert local_ai.base_url("openai", s) == "http://box:8000/v1"
    assert local_ai.base_url("ollama", s) == local_ai.OLLAMA_BASE
    any_kind = _settings("http://box:9999")  # no kind saved: a hand-written config
    assert local_ai.base_url("ollama", any_kind) == local_ai.base_url("openai", any_kind)


class KeyedServer(BaseHTTPRequestHandler):
    """An OpenAI-compatible server that wants a key, like vLLM with --api-key."""

    def log_message(self, *_args: Any) -> None:
        pass

    def do_GET(self) -> None:
        if self.headers.get("Authorization") != "Bearer s3cret-local":
            self.send_error(401)
            return
        data = json.dumps({"data": [{"id": "qwen-vl"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_a_server_that_wants_a_key_gets_it_on_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), KeyedServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    local_ai._reach_cache.clear()
    try:
        monkeypatch.delenv("LOCAL_LLM_API_KEY", raising=False)
        assert local_ai.problem("openai", base) is not None  # 401 without the key
        local_ai._reach_cache.clear()
        monkeypatch.setenv("LOCAL_LLM_API_KEY", "s3cret-local")
        assert local_ai.problem("openai", base) is None
        assert [m.name for m in local_ai.list_models("openai", base)] == ["qwen-vl"]
    finally:
        server.shutdown()
        local_ai._reach_cache.clear()


def test_another_website_cannot_aim_the_model_lookup(ollama: str, tmp_path: Path) -> None:
    """The lookup calls whatever address it is given, so it must not be a GET: only
    non-GET requests are refused from other origins."""
    c = TestClient(
        create_app(workspace_root=tmp_path / "ws", ui_dir=None, start_jobs=False,
                   user_config=tmp_path / "config.toml"),
        base_url="http://127.0.0.1:8765",
    )  # fmt: skip
    url = "/api/v1/settings/local-models"
    assert c.get(url, params={"api_base": ollama}).status_code in (404, 405)  # no GET
    foreign = c.post(url, json={"api_base": ollama}, headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403
    own = c.post(url, json={"api_base": ollama}, headers={"Origin": "http://127.0.0.1:8765"})
    assert own.status_code == 200 and own.json()["running"]
    assert c.post(url, json={"api_base": "file:///etc/passwd"}).status_code == 422


def test_strict_schema_requires_every_field() -> None:
    from buckclips.detect.prompts import Rerank

    schema = local_ai.strict_schema(Rerank.model_json_schema())
    item = schema["$defs"]["RankItem"]
    assert set(item["required"]) == set(item["properties"])
    assert item["properties"]["reason"]["minLength"] == 1  # "" is not an answer
    assert {"type": "null"} in item["properties"]["hook"]["anyOf"]  # may still be null
    assert "required" not in Rerank.model_json_schema()["$defs"]["RankItem"]["properties"]


def test_stopping_the_server_does_not_invalidate_finished_work(
    ollama: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cache keys ask "is it set up", not "is it answering": quitting Ollama used to
    rebuild plans and replace AI titles with fallback ones on the next render."""
    from buckclips.detect.rank import _keys_present
    from buckclips.package.stage import _package_key, _upgradable
    from buckclips.providers import provider_configured
    from buckclips.render.plan import _plan_settings

    monkeypatch.chdir(tmp_path)  # no ./.env from the checkout
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    models = {r: "ollama_chat/qwen3:8b" for r in ("bulk", "rank", "vision", "package")}
    up, down = _settings(ollama, **models), _settings("http://127.0.0.1:9", **models)
    assert provider_ready("ollama_chat/qwen3:8b", down)[0] is False  # really not answering
    assert provider_configured("ollama_chat/qwen3:8b", down) is True
    assert _keys_present(up) == _keys_present(down)
    assert _package_key(up) == _package_key(down)
    assert _plan_settings(up) == _plan_settings(down)
    # The other direction: fallback titles are redone once the server is back.
    assert _upgradable(up) and not _upgradable(down)
    # Hosted models keep following their key.
    assert provider_configured("anthropic/claude-haiku-5-5", _settings(ollama)) is False


def test_a_text_only_local_setup_counts_as_ready(
    ollama: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No vision model and no hosted key: ranking and titles work, so the app must not
    say "No AI key yet"."""
    monkeypatch.chdir(tmp_path)  # no ./.env from the checkout
    for var in ("ANTHROPIC_API_KEY", "OLLAMA_API_BASE"):
        monkeypatch.delenv(var, raising=False)
    c = TestClient(
        create_app(workspace_root=tmp_path / "ws", ui_dir=None, start_jobs=False,
                   user_config=tmp_path / "config.toml"),
        base_url="http://127.0.0.1:8765",
    )  # fmt: skip
    text = "ollama_chat/qwen3:8b"
    saved = c.put("/api/v1/settings/models", json={
        "bulk": text, "rank": text, "package": text, "api_base": ollama, "api_base_kind": "ollama",
    })  # fmt: skip
    assert saved.status_code == 200, saved.text
    view = c.get("/api/v1/settings").json()
    assert view["models"]["vision"]["ready"] is False  # still the hosted default, no key
    assert view["llm_ready"] is True
