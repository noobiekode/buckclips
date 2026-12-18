"""``buckclips mcp``: let AI agents (Claude, Cursor, …) make and edit clips.

A Model Context Protocol server over stdio. It shares the job store with
``buckclips serve``, so jobs an agent starts also appear in the web app (and the
other way round); its own worker takes jobs from the same queue. Clip files are
returned as absolute paths, since the agent runs on this computer.

Add it to a client, e.g. Claude Code::

    claude mcp add buckclips -- uv run --directory /path/to/buckclips buckclips mcp
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import Context, MCPServer

from buckclips.config import CaptionStyleName, SafeZoneName, load_settings
from buckclips.pipeline import Workspace
from buckclips_server import projects
from buckclips_server.jobs import FINAL, LOCAL_OWNER, Job, JobManager, SQLiteJobStore

INSTRUCTIONS = """buckclips finds the best moments in gaming streams and videos and cuts them
into ready-to-post clips (9:16 shorts with captions, and 16:9 long cuts).

- make_clips(source): a YouTube/Twitch/Kick link or a local video path. Takes minutes
  (download, transcription, rendering); by default it waits and reports progress.
- list_projects / get_clips(project): clip files (absolute paths), titles, post text,
  scores and why each clip was picked.
- edit_clip: change a clip's start/end (source seconds), title, description or hashtags,
  then it is re-rendered.
- check_setup: whether FFmpeg, captions, transcription and AI keys are ready (with fixes).
- export_clip: copy a clip's video, thumbnail and post text to a folder.
- delete_project: only when the user asks, with confirm=true.
Only clip content the user owns or has permission to use."""

_POLL_S = 2.0


def _src(clip: dict[str, Any], key: str) -> float | None:
    plan = clip.get("plan")
    return round(plan[key] + plan.get("offset", 0.0), 3) if plan else None


class Clipper:
    """The state the tools share: settings, the project folder and the jobs."""

    def __init__(
        self,
        config_path: Path | None = None,
        *,
        root: Path | None = None,
        jobs: JobManager | None = None,
    ) -> None:
        """Args:
        config_path: Project config file.
        root: The projects folder; from the settings when None.
        jobs: An existing job manager to share (``buckclips serve --mcp``); when
            None, the MCP server gets its own worker on the shared job store.
        """
        self.config_path = config_path
        if root is None:
            root = load_settings(config_path).paths.workspace_root.expanduser()
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.owns_jobs = jobs is None
        if jobs is None:
            store = SQLiteJobStore(self.root / ".buckclips" / "jobs.sqlite")
            jobs = JobManager(
                store, spaces=lambda _owner: self.root, config_path=config_path, lanes=("work",)
            )
        self.jobs = jobs

    def start(self) -> None:
        # recover=False: a `buckclips serve` may be running jobs from the same store.
        if self.owns_jobs:
            self.jobs.start(recover=False)

    def project(self, project_id: str) -> Workspace:
        root = self.root / project_id
        if "/" in project_id or project_id.startswith(".") or not projects.is_project(root):
            raise ValueError(f"no project {project_id!r}; call list_projects")
        return Workspace(root)

    def clips(self, ws: Workspace) -> list[dict[str, Any]]:
        out = []
        for c in projects.vod_clips(ws):
            out.append(
                {
                    "id": c["id"],
                    "format": "short (9:16)" if c["format"] == "short_9x16" else "long cut (16:9)",
                    "video": str(ws.root / c["video"]),
                    "thumbnail": str(ws.root / c["thumbnail"]) if c["thumbnail"] else None,
                    "title": c["title"],
                    "post_text": c["post_text"],
                    "duration_s": round(c["duration"], 1),
                    "score": round(c["score"] * 100) if c["score"] is not None else None,
                    # In the original video's time, also when only part of it is clipped.
                    "source_start_s": _src(c, "start"),
                    "source_end_s": _src(c, "end"),
                    "why": (c["why"] or {}).get("reason"),
                    "score_breakdown": (c["why"] or {}).get("breakdown") or {},
                    "missing": c["missing"],
                }
            )
        return out

    async def wait(self, job: Job, ctx: Context | None) -> Job:
        """Poll a job until it ends, reporting stage progress to the client."""
        from buckclips_server.jobs import lane_kinds

        order = [
            "ingest.probe", "ingest.analysis", "ingest.chat", "transcribe", "signals",
            "detect.candidates", "detect.rank", "layout", "plan", "ingest.ranges", "render",
            "package",
        ]  # fmt: skip
        last = None
        while True:
            current = await asyncio.to_thread(self.jobs.store.get, job.id)
            if current is None:
                raise ValueError("the job disappeared")
            if current.status in FINAL:
                return current
            stage = current.progress.get("stage")
            if ctx is not None and stage != last and current.kind in lane_kinds("work"):
                last = stage
                done = order.index(stage) if stage in order else 0
                with contextlib.suppress(Exception):
                    await ctx.report_progress(done, len(order), f"{stage or 'queued'}")
            await asyncio.sleep(_POLL_S)


def build_mcp(config_path: Path | None = None, clipper: Clipper | None = None) -> MCPServer:
    """The MCP server with its tools (jobs start when the server runs).

    Args:
        config_path: Project config file.
        clipper: Shared state (``buckclips serve --mcp`` passes its own job queue).
    """
    from buckclips_server.app import PlanEdit, apply_edit

    clipper = clipper or Clipper(config_path)
    server: MCPServer = MCPServer(name="buckclips", instructions=INSTRUCTIONS)

    def result(job: Job) -> dict[str, Any]:
        out: dict[str, Any] = {"job": job.id, "status": job.status, "project": job.project}
        if job.status == "failed":
            out["error"] = job.error
            if job.hint:
                out["hint"] = job.hint
        if job.status == "done" and job.project:
            ws = clipper.project(job.project.split("/")[0])
            out["clips"] = clipper.clips(ws)
            gallery = ws.path("gallery.html")
            if gallery.exists():
                out["gallery"] = str(gallery)
        return out

    @server.tool()
    async def make_clips(
        source: str,
        clip_length: Literal["auto", "short", "medium", "long"] = "auto",
        preset: str | None = None,
        long_cuts: bool = True,
        language: str | None = None,
        caption_style: CaptionStyleName | Literal["none"] | None = None,
        safe_zone: SafeZoneName | None = None,
        find: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        wait: bool = True,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Find the best moments in a video or stream VOD and render them as clips.

        Args:
            source: A video URL (YouTube, Twitch, Kick, …) or a local video file path.
            clip_length: Shorts length: short (12-35 s), medium (25-60 s), long (45-90 s).
            preset: Game type: default, fps, moba, horror or chatting.
            long_cuts: Also make 5-10 minute 16:9 cuts.
            language: Spoken language code (e.g. en, hi); detected when omitted.
            caption_style: Caption look (list_caption_styles), "none" for no captions,
                or omit for the configured style.
            safe_zone: Keep shorts' captions clear of these apps' buttons and text:
                all, tiktok, shorts, reels or none; omit for the configured one.
            find: A moment to look for first, in plain words ("when I clutch the 1v4",
                "the part about Lord Byron"); clips showing it rank first.
            from_time: Only clip the video from here on, e.g. "1:20:00" (only that part
                is downloaded and analysed: faster and cheaper on long streams).
            to_time: Only clip the video up to here, e.g. "2:05:00".
            wait: Wait for the clips (minutes). False returns a job id at once.
        """
        from buckclips.actions import detect_presets
        from buckclips.ingest import is_local_source
        from buckclips.project import project_id_for

        source = source.strip()
        if "://" in source:
            if not source.lower().startswith(("http://", "https://")):
                raise ValueError("give an http(s) link or a local file path")
        elif is_local_source(source):
            source = str(Path(source).expanduser().resolve())
        else:
            raise ValueError(f"not a link and no such file: {source}")
        if preset and preset not in detect_presets():
            raise ValueError(f"preset must be one of {detect_presets()}")
        from buckclips.actions import clip_part

        part = clip_part(from_time, to_time)
        pid = project_id_for(source, part)
        running = clipper.jobs.store.list_jobs(5, pid, None, active_only=True)
        job = running[0] if running else clipper.jobs.submit(
            "run",
            {"source": source, "clip_length": clip_length, "preset": preset,
             "long_cuts": None if long_cuts else False, "language": language,
             "caption_style": caption_style, "safe_zone": safe_zone,
             "find": find.strip()[:300] if find else None,
             "from_time": from_time, "to_time": to_time},
            pid,
            LOCAL_OWNER,
        )  # fmt: skip
        if not wait:
            return {"job": job.id, "status": job.status, "project": pid,
                    "note": "call job_status(job) until it is done"}  # fmt: skip
        return result(await clipper.wait(job, ctx))

    @server.tool()
    def list_caption_styles() -> list[dict[str, str]]:
        """The caption looks clips can use, for make_clips and edit_clip's caption_style."""
        from buckclips.render.captions import STYLES

        default = load_settings(clipper.config_path).captions.style
        return [{"id": k, "name": s.name, "look": s.hint,
                 **({"default": "yes"} if k == default else {})}
                for k, s in STYLES.items()]  # fmt: skip

    @server.tool()
    def list_projects() -> list[dict[str, Any]]:
        """Projects made so far (newest first), with their status and clip counts."""
        return [
            {k: p[k] for k in ("id", "kind", "title", "source", "status", "clip_count", "duration")}
            for p in projects.list_projects(clipper.root)
        ]

    @server.tool()
    def get_clips(project: str) -> dict[str, Any]:
        """A project's clips: file paths, titles, post text, scores and why each was picked."""
        ws = clipper.project(project)
        data = projects.summary(ws) or {}
        return {"project": project, "title": data.get("title"), "status": data.get("status"),
                "clips": clipper.clips(ws)}  # fmt: skip

    @server.tool()
    async def edit_clip(
        project: str,
        clip_id: str,
        start: float | None = None,
        end: float | None = None,
        title: str | None = None,
        caption: str | None = None,
        hashtags: list[str] | None = None,
        caption_style: CaptionStyleName | None = None,
        follow: Literal["speaker", "action", "split"] | None = None,
        wait: bool = True,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Change one clip (times are seconds in the source video) and re-render it.

        Args:
            project: Project id from list_projects.
            clip_id: Clip id from get_clips (e.g. s03).
            start: New start in source seconds.
            end: New end in source seconds.
            title: New title.
            caption: New description.
            hashtags: New hashtags (without #).
            caption_style: New caption look (list_caption_styles).
            follow: Shorts only. "speaker" frames whoever is talking and cuts between
                people (podcasts, interviews); "action" follows the motion; "split"
                shows two people on screen together in two stacked bands.
            wait: Wait for the re-render.
        """
        ws = clipper.project(project)
        plan = ws.path(f"plans/{clip_id}.json")
        if not plan.is_file():
            raise ValueError(f"no clip {clip_id!r} in {project}")
        from buckclips.models import SourceInfo
        from buckclips.pipeline import read_model

        source = read_model(ws.path("source.json"), SourceInfo)
        shift = source.clip_range.start if source.clip_range else 0.0
        start = None if start is None else max(0.0, start - shift)
        end = None if end is None else max(0.0, end - shift)
        edit = PlanEdit(start=start, end=end, title=title, caption=caption, hashtags=hashtags,
                        caption_style=caption_style,
                        crop_follow=follow if follow != "split" else None,
                        layout={"speaker": "crop", "split": "split"}.get(follow or ""))  # fmt: skip
        from fastapi import HTTPException

        try:
            apply_edit(plan, edit, load_settings(clipper.config_path))
        except HTTPException as exc:
            # The agent sees the reason ("Two people aren't on screen…"), not a bare
            # "Error executing tool".
            raise ValueError(str(exc.detail)) from exc
        job = clipper.jobs.submit("render", {}, project, LOCAL_OWNER)
        if not wait:
            return {"job": job.id, "status": job.status}
        done = await clipper.wait(job, ctx)
        out = result(done)
        out["clips"] = [c for c in out.get("clips", []) if c["id"] == clip_id]
        return out

    @server.tool()
    def job_status(job: str) -> dict[str, Any]:
        """Where a job is (stage and progress), and its clips once it's done."""
        found = clipper.jobs.store.get(job)
        if found is None:
            raise ValueError(f"no job {job!r}")
        out = result(found)
        if found.status not in FINAL:
            out["progress"] = found.progress
        return out

    @server.tool()
    def cancel_job(job: str) -> dict[str, Any]:
        """Stop a queued or running job (downloads and renders are killed)."""
        return {"cancelled": clipper.jobs.cancel(job)}

    @server.tool()
    def check_setup() -> dict[str, Any]:
        """Is this computer ready to make clips? FFmpeg, captions, transcription and AI
        keys, each with a fix when something is missing, plus the stream types."""
        from buckclips.actions import detect_presets
        from buckclips.doctor import run_checks

        settings = load_settings(clipper.config_path)
        checks = [
            {"name": c.name, "status": c.status.value, "detail": c.detail, "fix": c.fix}
            for c in run_checks(settings)
        ]
        return {
            "ready": all(c["status"] != "fail" for c in checks),
            "checks": checks,
            "models": settings.models.model_dump(),
            "stream_types": detect_presets(),
            "projects_folder": str(clipper.root),
        }

    @server.tool()
    def export_clip(project: str, clip: str, folder: str) -> dict[str, Any]:
        """Copy a clip's video, thumbnail and post text (title, description, hashtags)
        into a folder the user chose, e.g. ~/Desktop/clips. Returns the new paths."""
        import shutil

        ws = clipper.project(project)
        found = next((c for c in clipper.clips(ws) if c["id"] == clip), None)
        if found is None:
            raise ValueError(f"no clip {clip!r} in {project}; call get_clips")
        if found["missing"]:
            raise ValueError(f"clip {clip!r} hasn't been rendered (or its file is gone)")
        dest = Path(folder).expanduser().resolve()
        dest.mkdir(parents=True, exist_ok=True)
        stem = f"{project}-{clip}"
        out: dict[str, Any] = {"folder": str(dest)}
        video = dest / f"{stem}.mp4"
        shutil.copy2(found["video"], video)
        out["video"] = str(video)
        if found["thumbnail"]:
            thumb = dest / f"{stem}.jpg"
            shutil.copy2(found["thumbnail"], thumb)
            out["thumbnail"] = str(thumb)
        text = dest / f"{stem}.txt"
        text.write_text(f"{found['title']}\n\n{found['post_text']}\n", encoding="utf-8")
        out["post_text"] = str(text)
        return out

    @server.tool()
    def delete_project(project: str, confirm: bool = False) -> dict[str, Any]:
        """Delete a project and all its files (source video, clips, plans). This can't be
        undone: only call it when the user asked to delete this project, with confirm=true."""
        import shutil

        ws = clipper.project(project)
        if not confirm:
            raise ValueError("deleting can't be undone; ask the user, then pass confirm=true")
        if clipper.jobs.store.list_jobs(5, project, LOCAL_OWNER, active_only=True):
            raise ValueError("a job is working on this project; cancel it first")
        shutil.rmtree(ws.root)
        return {"deleted": project}

    server._buckclips = clipper  # type: ignore[attr-defined]  # for `run_mcp` and tests
    return server


def run_mcp(config_path: Path | None = None) -> None:
    """Serve MCP over stdio until the client disconnects."""
    server = build_mcp(config_path)
    clipper: Clipper = server._buckclips  # type: ignore[attr-defined]
    clipper.start()
    try:
        server.run("stdio")
    finally:
        clipper.jobs.shutdown()
