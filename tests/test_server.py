"""The local server: security checks, project views, plan edits, uploads and jobs."""

from __future__ import annotations

import json
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from buckclips.models import (
    AudioPlan,
    CaptionPlan,
    ClipFormat,
    CropKey,
    EditPlan,
    Layout,
    PlanEntry,
    PlanIndex,
    RenderedClip,
    RenderedClips,
    StageRecord,
    StageStatus,
    TimeRange,
    Word,
)
from buckclips.pipeline import Workspace, mark_interrupted, read_model, write_model
from buckclips_server import create_app
from buckclips_server.jobs import SQLiteJobStore

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
BASE = "http://127.0.0.1"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)  # no ./.env or ./buckclips.toml from the checkout
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "projects"
    path.mkdir()
    return path


def _client(root: Path, **kwargs: Any) -> TestClient:
    app = create_app(workspace_root=root, ui_dir=None, start_jobs=False, **kwargs)
    return TestClient(app, base_url=BASE)


def _project(root: Path, name: str = "demo-1234") -> Workspace:
    """A small finished project: one rendered short with a plan and captions."""
    ws = Workspace.open_or_create(root / name, source="https://example.com/v")
    manifest = ws.load_manifest()
    manifest.stages["render"] = StageRecord(status=StageStatus.DONE)
    ws.save_manifest(manifest)
    words = [Word(start=10 + i, end=10.8 + i, text=f" w{i}") for i in range(10)]
    plan = EditPlan(
        id="s01",
        format=ClipFormat.SHORT_9X16,
        segments=[TimeRange(start=10, end=20)],
        layout=Layout(kind="crop", crop_track=[CropKey(t=10, x=0.5)]),
        captions=CaptionPlan(words=words, display=[w.text for w in words]),
        audio=AudioPlan(target_lufs=-14, true_peak_db=-1, lra=11),
    )
    write_model(ws.path("plans/s01.json"), plan)
    write_model(
        ws.path("plans/index.json"),
        PlanIndex(
            plans=[PlanEntry(id="s01", path="plans/s01.json", format=plan.format, score=0.9)]
        ),
    )
    clip_path = ws.path("clips/s01/video.mp4")
    clip_path.parent.mkdir(parents=True)
    clip_path.write_bytes(b"0123456789" * 100)
    rendered = RenderedClip(id="s01", path="clips/s01/video.mp4", format=plan.format,
                            width=1080, height=1920, fps=30, duration=10, encoder="libx264",
                            key="k")  # fmt: skip
    write_model(ws.path("clips/index.json"), RenderedClips(clips=[rendered]))
    return ws


# --- security -----------------------------------------------------------------------


def test_foreign_host_is_refused(root: Path) -> None:
    c = _client(root)
    assert c.get("/api/v1/health").status_code == 200
    assert c.get("/api/v1/health", headers={"host": "evil.example"}).status_code == 403
    assert c.get("/api/v1/health", headers={"host": "localhost:8765"}).status_code == 200


def test_cross_origin_changes_are_refused(root: Path) -> None:
    c = _client(root)
    r = c.post("/api/v1/runs", json={"source": "https://x.y/v"},
               headers={"origin": "https://evil.example"})  # fmt: skip
    assert r.status_code == 403
    # Reading is fine (browsers block cross-origin reads without CORS anyway).
    assert c.get("/api/v1/projects", headers={"origin": "https://evil.example"}).status_code == 200


def test_files_cannot_escape_the_project(root: Path) -> None:
    _project(root)
    (root / "secret.txt").write_text("no")
    c = _client(root)
    ok = c.get("/api/v1/projects/demo-1234/files/clips/s01/video.mp4")
    assert ok.status_code == 200
    for bad in (
        "../secret.txt",
        "..%2Fsecret.txt",
        "/etc/passwd",
        "manifest.json/../../secret.txt",
    ):
        assert c.get(f"/api/v1/projects/demo-1234/files/{bad}").status_code == 404
    assert c.get("/api/v1/projects/..%2Fprojects/files/x").status_code == 404


def test_video_files_support_ranges(root: Path) -> None:
    _project(root)
    r = _client(root).get(
        "/api/v1/projects/demo-1234/files/clips/s01/video.mp4", headers={"Range": "bytes=10-19"}
    )
    assert r.status_code == 206
    assert r.content == b"0123456789"
    assert r.headers["content-range"] == "bytes 10-19/1000"


# --- projects -----------------------------------------------------------------------


def test_project_list_and_detail(root: Path) -> None:
    _project(root)
    (root / "not-a-project").mkdir()
    c = _client(root)
    items = c.get("/api/v1/projects").json()["projects"]
    assert [p["id"] for p in items] == ["demo-1234"]
    assert items[0]["clip_count"] == 1
    d = c.get("/api/v1/projects/demo-1234").json()
    assert d["clips"][0]["video"] == "clips/s01/video.mp4"
    assert d["clips"][0]["version"]  # changes per render, for cache-busting file URLs
    assert d["clips"][0]["missing"] is False
    assert d["clips"][0]["plan"]["start"] == 10
    assert c.get("/api/v1/projects/nope").status_code == 404


def test_missing_videos_are_flagged(root: Path) -> None:
    ws = _project(root)
    ws.path("clips/s01/video.mp4").unlink()
    d = _client(root).get("/api/v1/projects/demo-1234").json()
    assert d["clips"][0]["missing"] is True


def test_plan_edit_trims_and_keeps_captions_aligned(root: Path) -> None:
    ws = _project(root)
    c = _client(root)
    r = c.put("/api/v1/projects/demo-1234/plans/s01",
              json={"start": 12.5, "end": 16, "title": " New title ", "hashtags": ["#a", " b", ""],
                    "caption_style": "pop"})  # fmt: skip
    assert r.status_code == 200, r.text
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.segments == [TimeRange(start=12.5, end=16)]
    assert plan.metadata.title == "New title"
    assert plan.metadata.hashtags == ["a", "b"]
    assert plan.captions is not None and plan.captions.style == "pop"
    assert [w.text for w in plan.captions.words] == [" w2", " w3", " w4", " w5"]
    assert plan.captions.display == [" w2", " w3", " w4", " w5"]
    too_short = c.put("/api/v1/projects/demo-1234/plans/s01", json={"start": 15, "end": 15.5})
    assert too_short.status_code == 422
    assert c.put("/api/v1/projects/demo-1234/plans/..%2Fx", json={}).status_code in (404, 405)


def test_plan_edit_brings_in_transcript_words_for_new_time(root: Path) -> None:
    from buckclips.models import Segment, Transcript

    ws = _project(root)
    # The plan has w0..w9 at 10..19; the transcript runs on to 30 s.
    words = [Word(start=10 + i, end=10.8 + i, text=f" w{i}") for i in range(20)]
    seg = Segment(start=10, end=30, text="x", words=words)
    write_model(ws.path("transcript.json"),
                Transcript(backend="x", model="y", duration=30, segments=[seg]))  # fmt: skip
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.captions is not None and plan.captions.display is not None
    display = list(plan.captions.display)
    display[3] = " fixed"  # a typo fixed by hand
    plan.captions = plan.captions.model_copy(update={"display": display})
    write_model(ws.path("plans/s01.json"), plan)
    c = _client(root)

    r = c.put("/api/v1/projects/demo-1234/plans/s01", json={"end": 24})
    assert r.status_code == 200, r.text
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.captions is not None
    assert [w.text for w in plan.captions.words] == [f" w{i}" for i in range(14)]
    assert plan.captions.display is not None and len(plan.captions.display) == 14
    assert plan.captions.display[3] == " fixed" and plan.captions.display[12] == "w12"

    # Trimmed to a later part only: the old words are gone, the new part has words.
    r = c.put("/api/v1/projects/demo-1234/plans/s01", json={"start": 21.5, "end": 26})
    assert r.status_code == 200, r.text
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.captions is not None
    assert [w.text for w in plan.captions.words] == [f" w{i}" for i in range(11, 16)]


def test_plan_edit_without_transcript_keeps_only_old_words(root: Path) -> None:
    ws = _project(root)
    r = _client(root).put("/api/v1/projects/demo-1234/plans/s01", json={"end": 25})
    assert r.status_code == 200, r.text
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.captions is not None and len(plan.captions.words) == 10


def test_caption_look_per_clip_and_for_all_clips(root: Path) -> None:
    ws = _project(root)
    c = _client(root)
    look = {"font": "Poppins SemiBold", "text": "00FF88", "accent": "FF0000", "size": 1.2}
    r = c.put("/api/v1/projects/demo-1234/plans/s01", json={"caption_look": look})
    assert r.status_code == 200, r.text
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.captions is not None and plan.captions.look is not None
    assert plan.captions.look.accent == "FF0000"
    d = c.get("/api/v1/projects/demo-1234").json()
    assert d["clips"][0]["plan"]["caption_look"]["text"] == "00FF88"
    bad = c.put("/api/v1/projects/demo-1234/plans/s01", json={"caption_look": {"font": "a,b"}})
    assert bad.status_code == 422

    r = c.put("/api/v1/projects/demo-1234/captions",
              json={"caption_style": "neon", "caption_look": {}})  # fmt: skip
    assert r.status_code == 200 and r.json() == {"changed": 1}
    plan = read_model(ws.path("plans/s01.json"), EditPlan)
    assert plan.captions is not None and plan.captions.style == "neon"
    assert plan.captions.look is None  # {} clears the look


def test_layout_switch_fills_in_what_the_layout_needs(root: Path) -> None:
    from buckclips.models import Box, FacecamInfo

    ws = _project(root)
    c = _client(root)
    fit = c.put("/api/v1/projects/demo-1234/plans/s01", json={"layout": "fit"})
    assert fit.status_code == 200 and fit.json()["layout"]["kind"] == "fit"
    no_cam = c.put("/api/v1/projects/demo-1234/plans/s01", json={"layout": "stacked"})
    assert no_cam.status_code == 422 and "facecam" in no_cam.json()["detail"]
    box = Box(x=0.7, y=0.0, w=0.3, h=0.3)
    write_model(ws.path("facecam.json"), FacecamInfo(found=True, box=box, source="auto"))
    stacked = c.put("/api/v1/projects/demo-1234/plans/s01", json={"layout": "stacked"})
    assert stacked.status_code == 200, stacked.text
    assert stacked.json()["layout"]["facecam"]["x"] == 0.7


def test_follow_speaker_retracks_the_crop(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from buckclips.models import CropKey, Layout
    from buckclips.render import plan as plan_mod

    _project(root)
    c = _client(root)
    asked: list[str] = []

    def fake_retrack(root_: Path, settings: object, plan: EditPlan, follow: str) -> Layout:
        asked.append(follow)
        if follow == "speaker" and asked.count("speaker") > 1:
            raise ValueError("No one is on camera in this clip")
        keys = [CropKey(t=plan.span.start, x=0.3), CropKey(t=plan.span.start + 2, x=0.3),
                CropKey(t=plan.span.start + 2, x=0.7)]  # fmt: skip
        return Layout(kind="crop", crop_track=keys, tracking="speaker")

    monkeypatch.setattr(plan_mod, "retrack", fake_retrack)
    r = c.put("/api/v1/projects/demo-1234/plans/s01",
              json={"layout": "crop", "crop_follow": "speaker"})  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["layout"]["tracking"] == "speaker" and asked == ["speaker"]
    view = c.get("/api/v1/projects/demo-1234").json()["clips"][0]["plan"]
    assert view["layout"] == "crop" and view["tracking"] == "speaker"
    again = c.put("/api/v1/projects/demo-1234/plans/s01", json={"crop_follow": "speaker"})
    assert again.status_code == 422 and "on camera" in again.json()["detail"]
    bad = c.put("/api/v1/projects/demo-1234/plans/s01", json={"crop_follow": "faces"})
    assert bad.status_code == 422


def test_transcript_window(root: Path) -> None:
    from buckclips.models import Segment, Transcript

    ws = _project(root)
    words = [Word(start=float(i), end=i + 0.5, text=f" t{i}") for i in range(30)]
    seg = Segment(start=0, end=30, text="x", words=words)
    write_model(ws.path("transcript.json"),
                Transcript(backend="x", model="y", duration=30, segments=[seg]))  # fmt: skip
    c = _client(root)
    got = c.get("/api/v1/projects/demo-1234/transcript?start=10&end=13").json()["words"]
    assert [w["text"] for w in got] == [" t10", " t11", " t12"]
    assert c.get("/api/v1/projects/demo-1234/transcript?start=0&end=4000").status_code == 422


def test_delete_project(root: Path) -> None:
    _project(root)
    c = _client(root)
    assert c.delete("/api/v1/projects/demo-1234").status_code == 200
    assert not (root / "demo-1234").exists()


# --- runs and uploads ---------------------------------------------------------------


def test_run_validates_sources(root: Path, tmp_path: Path) -> None:
    c = _client(root)
    assert c.post("/api/v1/runs", json={"source": "not a link"}).status_code == 422
    assert c.post("/api/v1/runs", json={"source": "file:///etc/passwd"}).status_code == 422
    assert (
        c.post("/api/v1/runs", json={"source": "https://x.y/v", "until": "nope"}).status_code == 422
    )
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    too_long = {"source": str(video), "find": "x" * 301}
    assert c.post("/api/v1/runs", json=too_long).status_code == 422
    job = c.post("/api/v1/runs", json={"source": str(video), "find": "the boss fight"}).json()
    assert job["status"] == "queued" and job["kind"] == "run"
    assert job["params"]["find"] == "the boss fight"
    bad = c.post("/api/v1/runs", json={"source": str(video), "from_time": "later"})
    assert bad.status_code == 422 and "from" in bad.json()["detail"]
    short = c.post("/api/v1/runs", json={"source": str(video), "from_time": "1:00",
                                         "to_time": "1:10"})  # fmt: skip
    assert short.status_code == 422 and "30 seconds" in short.json()["detail"]
    part = c.post("/api/v1/runs", json={"source": str(video), "from_time": "1:00",
                                        "to_time": "5:00"}).json()  # fmt: skip
    # Another part of the same video is another project, queued on its own.
    assert part["project"] != job["project"] and part.get("existing") is not True
    again = c.post("/api/v1/runs", json={"source": str(video)}).json()
    assert again["id"] == job["id"] and again["existing"] is True  # not queued twice


def test_a_just_started_run_shows_as_starting(root: Path, tmp_path: Path) -> None:
    # The project folder appears only once the job's first step runs; until then
    # the project page must show the run starting, not "no such project".
    c = _client(root)
    video = tmp_path / "fresh.mp4"
    video.write_bytes(b"x")
    job = c.post("/api/v1/runs", json={"source": str(video)}).json()
    assert not (root / job["project"]).exists()
    r = c.get(f"/api/v1/projects/{job['project']}")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["pending"] is True and data["status"] == "running"
    assert data["jobs"][0]["id"] == job["id"] and data["clips"] == []
    assert c.get("/api/v1/projects/never-started").status_code == 404


def test_hosted_mode_refuses_local_paths(root: Path, tmp_path: Path) -> None:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    c = _client(root, allow_local_paths=False)
    assert c.post("/api/v1/runs", json={"source": str(video)}).status_code == 422


def test_upload_then_run(root: Path) -> None:
    c = _client(root, allow_local_paths=False)
    r = c.put("/api/v1/uploads/My Clip!.mp4", content=b"\x00" * 2048)
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["bytes"] == 2048 and up["id"].startswith("upload:")
    assert c.put("/api/v1/uploads/notes.txt", content=b"x").status_code == 415
    assert c.put("/api/v1/uploads/empty.mp4", content=b"").status_code == 400
    job = c.post("/api/v1/runs", json={"source": up["id"]}).json()
    assert job["status"] == "queued"
    assert c.post("/api/v1/runs", json={"source": "upload:../../x.mp4"}).status_code == 422


def test_owners_only_see_their_own_projects_and_jobs(root: Path) -> None:
    from fastapi import Request

    def owner(request: Request) -> str:
        return request.headers.get("x-user", "anon")

    spaces = {"a": root / "a", "b": root / "b"}
    _project(spaces["a"])
    c = _client(root, owner=owner, spaces=lambda o: spaces.get(o, root / "other"))
    assert len(c.get("/api/v1/projects", headers={"x-user": "a"}).json()["projects"]) == 1
    assert c.get("/api/v1/projects", headers={"x-user": "b"}).json()["projects"] == []
    assert c.get("/api/v1/projects/demo-1234", headers={"x-user": "b"}).status_code == 404
    job = c.post("/api/v1/runs", json={"source": "https://x.y/v"}, headers={"x-user": "a"}).json()
    assert c.get(f"/api/v1/jobs/{job['id']}", headers={"x-user": "b"}).status_code == 404
    assert c.post(f"/api/v1/jobs/{job['id']}/cancel", headers={"x-user": "b"}).status_code == 404
    assert c.get("/api/v1/jobs", headers={"x-user": "b"}).json()["jobs"] == []


# --- job store and manager -----------------------------------------------------------


def test_store_claims_each_job_once_and_keeps_events(tmp_path: Path) -> None:
    store = SQLiteJobStore(tmp_path / "jobs.sqlite")
    a = store.add("run", {"source": "x"}, "p")
    live = store.add("live", {}, None)
    assert store.claim("work").id == a.id  # type: ignore[union-attr]
    assert store.claim("work") is None
    assert store.claim("live").id == live.id  # type: ignore[union-attr]
    e1 = store.add_event(a.id, {"type": "progress"})
    e2 = store.add_event(a.id, {"type": "log"})
    assert [s for s, _ in store.events_since(a.id, 0)] == [e1, e2]
    assert store.events_since(a.id, e1) == [(e2, {"type": "log"})]
    assert store.last_event() == e2
    store.add_command(a.id, {"cmd": "cancel"})
    assert store.take_commands(a.id) == [{"cmd": "cancel"}]
    assert store.take_commands(a.id) == []
    stuck = store.fail_interrupted()
    assert {j.id for j in stuck} == {a.id, live.id}
    assert store.get(a.id).status == "failed"  # type: ignore[union-attr]


def test_mark_interrupted_fails_running_stages(tmp_path: Path) -> None:
    ws = Workspace.open_or_create(tmp_path / "p", source="x")
    m = ws.load_manifest()
    m.stages["transcribe"] = StageRecord(status=StageStatus.RUNNING,
                                         started_at=datetime.now(UTC))  # fmt: skip
    m.stages["ingest.probe"] = StageRecord(status=StageStatus.DONE)
    ws.save_manifest(m)
    assert mark_interrupted(ws, "cancelled") == ["transcribe"]
    after = ws.load_manifest().stages
    assert after["transcribe"].status is StageStatus.FAILED
    assert after["transcribe"].error == "cancelled"
    assert after["ingest.probe"].status is StageStatus.DONE


def _wait(
    c: TestClient, job_id: str, until: tuple[str, ...], timeout: float = 120
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = c.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in until:
            return dict(job)
        time.sleep(0.3)
    raise AssertionError(f"job {job_id} still {job['status']}")


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_a_real_job_runs_in_a_child_process_and_streams_events(root: Path, tmp_path: Path) -> None:
    from buckclips.media import find_tools
    from buckclips.testing.synth import SynthSpec, make_stream

    video = make_stream(find_tools(), tmp_path / "clip.mp4",
                        SynthSpec(duration=8, bursts=((2, 3),), width=320, height=180))  # fmt: skip
    app = create_app(workspace_root=root, ui_dir=None)
    with TestClient(app, base_url=BASE) as c:
        job = c.post("/api/v1/runs", json={"source": str(video), "until": "ingest.analysis"})
        assert job.status_code == 202, job.text
        done = _wait(c, job.json()["id"], ("done", "failed"))
        assert done["status"] == "done", done
        with c.stream("GET", f"/api/v1/jobs/{done['id']}/events") as events:
            body = "".join(events.iter_text())
        assert "event: project" in body and "ingest.analysis" in body and "event: end" in body
        project = c.get(f"/api/v1/projects/{done['project']}").json()
        assert {s["name"] for s in project["stages"]} == {"ingest.probe", "ingest.analysis"}


@pytest.mark.ffmpeg
@needs_ffmpeg
def test_cancel_kills_the_job_and_tidies_the_project(root: Path, tmp_path: Path) -> None:
    from buckclips.media import find_tools
    from buckclips.testing.synth import SynthSpec, make_stream

    video = make_stream(find_tools(), tmp_path / "long.mp4",
                        SynthSpec(duration=240, bursts=(), width=1280, height=720))  # fmt: skip
    app = create_app(workspace_root=root, ui_dir=None)
    with TestClient(app, base_url=BASE) as c:
        job = c.post("/api/v1/runs", json={"source": str(video)}).json()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            j = c.get(f"/api/v1/jobs/{job['id']}").json()
            if j["status"] == "running" and j["project"]:
                break
            time.sleep(0.2)
        time.sleep(1.0)
        c.post(f"/api/v1/jobs/{job['id']}/cancel")
        done = _wait(c, job["id"], ("cancelled", "done", "failed"), 60)
        assert done["status"] == "cancelled"
        stages = json.loads((root / done["project"] / "manifest.json").read_text())["stages"]
        assert all(s["status"] != "running" for s in stages.values())


def test_mcp_tools_list_and_read_projects(root: Path) -> None:
    import asyncio

    from buckclips_server.mcp_server import build_mcp

    _project(root.parent / "buckclips-projects")  # the default workspace in the cwd
    server = build_mcp()

    async def call(name: str, args: dict[str, Any]) -> Any:
        res = await server.call_tool(name, args)
        return res

    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} >= {"make_clips", "list_projects", "get_clips", "edit_clip"}
    listed = asyncio.run(call("list_projects", {}))
    assert "demo-1234" in str(listed)
    clips = asyncio.run(call("get_clips", {"project": "demo-1234"}))
    assert "video.mp4" in str(clips) and "s01" in str(clips)


def test_cors_only_for_listed_dev_origins(root: Path) -> None:
    dev = "http://localhost:3000"
    c = _client(root, extra_origins=(dev,))
    ok = c.get("/api/v1/projects", headers={"origin": dev})
    assert ok.headers.get("access-control-allow-origin") == dev
    other = c.get("/api/v1/projects", headers={"origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    assert (
        "access-control-allow-origin"
        not in _client(root).get("/api/v1/projects", headers={"origin": dev}).headers
    )


def test_settings_list_what_each_stream_type_listens_for(root: Path) -> None:
    """The Create page draws these as a meter, so every preset needs its weights."""
    with _client(root) as c:
        body = c.get("/api/v1/settings").json()
    assert set(body["preset_weights"]) == set(body["presets"])
    fps, chatting = body["preset_weights"]["fps"], body["preset_weights"]["chatting"]
    assert fps["audio.onset"] > chatting["audio.onset"]  # gunfire matters in shooters
    assert chatting["transcript.cues"] > fps["transcript.cues"]  # words matter in talk


# --- launch token ----------------------------------------------------

TOKEN = "t" * 32


def test_launch_token_required(root: Path) -> None:
    c = _client(root, launch_token=TOKEN)
    assert c.get("/api/v1/health").status_code == 401
    assert c.get("/api/v1/health", headers={"Authorization": "Bearer nope"}).status_code == 401
    ok = c.get("/api/v1/health", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200


def test_launch_page_sets_cookie_and_redirects_home(root: Path) -> None:
    c = _client(root, launch_token=TOKEN)
    assert c.get("/_launch?token=wrong", follow_redirects=False).status_code == 401
    r = c.get(f"/_launch?token={TOKEN}&next=https://evil.example", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    # The client keeps the cookie, like the desktop window does.
    assert c.get("/api/v1/health").status_code == 200


def test_launch_token_still_checks_host(root: Path) -> None:
    c = _client(root, launch_token=TOKEN)
    r = c.get(
        "/api/v1/health",
        headers={"Authorization": f"Bearer {TOKEN}", "Host": "evil.example"},
    )
    assert r.status_code == 403


def test_no_token_by_default(root: Path) -> None:
    assert _client(root).get("/api/v1/health").status_code == 200


def test_short_launch_token_refused(root: Path) -> None:
    with pytest.raises(ValueError):
        create_app(workspace_root=root, ui_dir=None, start_jobs=False, launch_token="x")


def test_an_ended_live_session_is_done_not_queued() -> None:
    from datetime import UTC, datetime

    from buckclips.models import LiveSession, Manifest
    from buckclips_server.projects import overall_status

    manifest = Manifest.new(project_id="live-x", created_at=datetime.now(UTC))
    session = LiveSession.new(status="ended", source="rtmp://127.0.0.1:1935/live", mode="rtmp",
                              started_at=datetime.now(UTC))  # fmt: skip
    assert overall_status(manifest, session) == "done"
    assert overall_status(manifest, session.model_copy(update={"status": "failed"})) == "failed"
    assert overall_status(manifest, session.model_copy(update={"status": "recording"})) == "live"
    assert overall_status(manifest, None) == "new"
