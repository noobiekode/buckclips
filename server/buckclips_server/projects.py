"""Read-only views of project workspaces for the API.

These only read artifacts (``manifest.json``, ``clips/index.json``, ``package.json``,
…) and shape them for the UI; nothing here runs pipeline logic. All file paths in
the output are relative to the project folder, to be fetched through
``/api/v1/projects/{id}/files/{path}``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from buckclips.detect.breakdown import breakdown
from buckclips.models import (
    ChatLog,
    ClipPackage,
    EditPlan,
    FacecamInfo,
    LiveClip,
    LiveClips,
    LiveSession,
    Manifest,
    Packages,
    PlanIndex,
    RenderedClip,
    RenderedClips,
    SourceInfo,
)
from buckclips.models.candidates import Candidate, Selection
from buckclips.pipeline import Workspace, read_model

if TYPE_CHECKING:
    from buckclips_server.jobs import Job

BEST_OF = "live/projects/best"


def _read(ws: Workspace, rel: str, model: Any) -> Any:
    path = ws.path(rel)
    if not path.exists():
        return None
    try:
        return read_model(path, model)
    except (ValidationError, ValueError, OSError):
        return None  # half-written or from an older schema: show what we can


def _stage_order() -> list[str]:
    from buckclips.pipeline.stages import default_stages

    return [s.name for s in default_stages()]


def is_project(path: Path) -> bool:
    return (path / "manifest.json").is_file()


def is_live(ws: Workspace) -> bool:
    return ws.path("live/session.json").exists()


def _chat_available(ws: Workspace) -> bool:
    chat = _read(ws, "chat.json", ChatLog)
    return bool(chat and chat.available)


def overall_status(manifest: Manifest, live: LiveSession | None = None) -> str:
    """One word for a project: running, failed, done, partial or new."""
    if live is not None and live.status in ("starting", "recording", "reconnecting"):
        return "live"
    statuses = [r.status.value for r in manifest.stages.values()]
    if live is not None and not statuses and live.status in ("ended", "stopped", "failed"):
        # A live project has no stages of its own (its windows do): its status is
        # the session's. Without this an ended session showed as "Queued".
        return "failed" if live.status == "failed" else "done"
    if "running" in statuses:
        return "running"
    if "failed" in statuses:
        errors = {r.error for r in manifest.stages.values() if r.status.value == "failed"}
        return "cancelled" if errors == {"cancelled"} else "failed"
    if not statuses:
        return "new"
    done = manifest.stages.get("package") or manifest.stages.get("render")
    if done is not None and done.status.value in ("done", "partial"):
        return "partial" if "partial" in statuses else "done"
    return "incomplete"


def summary(ws: Workspace) -> dict[str, Any] | None:
    """The card shown in the project list."""
    manifest = _read(ws, "manifest.json", Manifest)
    if manifest is None:
        return None
    source = _read(ws, "source.json", SourceInfo)
    session = _read(ws, "live/session.json", LiveSession)
    title = (
        (source.title if source else None)
        or ((session.title or session.channel) if session else None)
        or ws.root.name
    )
    clips = 0
    thumb: str | None = None
    if session is not None:
        live = _read(ws, "live/clips.json", LiveClips)
        if live is not None:
            shown = [c for c in live.clips if c.video and c.status in ("ready", "confirmed")]
            clips = len(shown)
            for c in reversed(shown):
                thumb = _live_thumb(ws, c)
                if thumb:
                    break
    else:
        rendered = _read(ws, "clips/index.json", RenderedClips)
        clips = len(rendered.clips) if rendered else 0
        pkgs = _read(ws, "package.json", Packages)
        if pkgs is not None:
            thumb = next((p.thumbnail for p in pkgs.clips if p.thumbnail), None)
    mtime = ws.manifest_path.stat().st_mtime
    return {
        "id": ws.root.name,
        "kind": "live" if session is not None else "vod",
        "title": title,
        "source": manifest.source,
        "platform": source.platform if source else (session.platform if session else None),
        "uploader": source.uploader if source else (session.channel if session else None),
        "duration": source.duration if source else (session.recorded_s if session else None),
        "created_at": manifest.created_at.isoformat(),
        "updated_at": mtime,
        "status": overall_status(manifest, session),
        "clip_count": clips,
        "thumbnail": thumb,
    }


def list_projects(root: Path) -> list[dict[str, Any]]:
    """Every project directly under the workspace root, newest first."""
    if not root.is_dir():
        return []
    items = []
    for child in root.iterdir():
        if child.is_dir() and not child.name.startswith(".") and is_project(child):
            s = summary(Workspace(child))
            if s is not None:
                items.append(s)
    items.sort(key=lambda s: s["updated_at"], reverse=True)
    return items


def _why(cand: Candidate | None) -> dict[str, Any] | None:
    if cand is None:
        return None
    llm = cand.why.llm or {}
    return {
        "reason": str(llm.get("rank_reason") or llm.get("reason") or "") or None,
        "hook": llm.get("hook"),
        "signals": cand.why.agreeing_signals,
        "peak": cand.why.peak_time,
        "signal_score": cand.signal_score,
        "notes": cand.why.boundary_notes,
        "vision": cand.why.vision,
        "breakdown": breakdown(cand.why),
        "match": _match(cand),
    }


def _match(cand: Candidate) -> dict[str, Any] | None:
    """How well a clip shows the moment asked for (``detect.find``), or None."""
    from buckclips.detect.find import match_of

    llm = cand.why.llm or {}
    if cand.why.find is None and "match" not in llm:
        return None
    found = cand.why.find or {}
    return {
        "score": round(100 * match_of(cand)),
        "text": found.get("text") or None,
        "reason": found.get("reason") or None,
    }


def _clip_view(
    clip: RenderedClip,
    plan: EditPlan | None,
    pkg: ClipPackage | None,
    cand: Candidate | None,
    prefix: str = "",
) -> dict[str, Any]:
    caption = pkg.caption if pkg else (plan.metadata.caption if plan else None) or ""
    tags = pkg.hashtags if pkg else (plan.metadata.hashtags if plan else [])
    title = (pkg.title if pkg else None) or (plan.metadata.title if plan else None) or clip.id
    tag_text = " ".join(f"#{t}" for t in tags)
    view: dict[str, Any] = {
        "id": clip.id,
        "format": clip.format.value,
        "width": clip.width,
        "height": clip.height,
        "duration": clip.duration,
        "fps": clip.fps,
        "video": prefix + clip.path,
        "thumbnail": (prefix + pkg.thumbnail) if pkg and pkg.thumbnail else None,
        # Changes with every render and every repackaging (which redraws the
        # thumbnail after the render): the UI adds it to file URLs so the new video
        # and thumbnail are fetched instead of shown from the browser's cache.
        "version": clip.key[:8] + (pkg.key[:8] if pkg else ""),
        "title": title,
        "caption": caption,
        "hashtags": tags,
        "post_text": f"{caption}\n\n{tag_text}".strip(),
        "text_source": pkg.source if pkg else None,
        "captions_burned": clip.captions_burned,
        "encoder": clip.encoder,
        "score": cand.score if cand else None,
        "categories": cand.categories if cand else [],
        "why": _why(cand),
        "plan": None,
    }
    if plan is not None:
        span = plan.span
        view["plan"] = {
            "path": f"{prefix}plans/{plan.id}.json",
            "start": span.start,
            "end": span.end,
            "segments": [s.model_dump() for s in plan.segments],
            "layout": plan.layout.kind,
            "cam_position": plan.layout.cam_position,
            "cam_shape": plan.layout.cam_shape,
            "tracking": plan.layout.tracking,
            "caption_style": plan.captions.style if plan.captions else None,
            "caption_look": (
                plan.captions.look.model_dump(exclude_none=True)
                if plan.captions and plan.captions.look
                else None
            ),
            "hook": plan.hook,
        }
    return view


def vod_clips(ws: Workspace, prefix: str = "") -> list[dict[str, Any]]:
    """Rendered clips of a VOD project, joined with plans, packaging and the 'why'."""
    rendered = _read(ws, "clips/index.json", RenderedClips)
    if rendered is None:
        return []
    pkgs = _read(ws, "package.json", Packages)
    by_pkg = {p.id: p for p in pkgs.clips} if pkgs else {}
    plans: dict[str, EditPlan] = {}
    index = _read(ws, "plans/index.json", PlanIndex)
    if index is not None:
        for entry in index.plans:
            plan = _read(ws, entry.path, EditPlan)
            if plan is not None:
                plans[entry.id] = plan
    sel = _read(ws, "selection.json", Selection)
    cands = {c.id: c for c in [*sel.short, *sel.long]} if sel else {}
    source = _read(ws, "source.json", SourceInfo)
    # Clipping only part of a video (ADR 0039): plans are in project time; this is
    # where project time 0 is in the original video.
    offset = source.clip_range.start if source and source.clip_range else 0.0
    out = []
    for clip in rendered.clips:
        plan = plans.get(clip.id)
        cand = cands.get(plan.provenance.candidate_id) if plan and plan.provenance else None
        view = _clip_view(clip, plan, by_pkg.get(clip.id), cand, prefix)
        if view.get("plan"):
            view["plan"]["offset"] = offset
        # Videos can be deleted to save space; the UI then offers to render again.
        view["missing"] = not ws.path(clip.path).exists()
        out.append(view)
    # Best first: shorts by score, then long cuts.
    out.sort(key=lambda c: (c["format"] != "short_9x16", -(c["score"] or 0)))
    return out


def _live_thumb(ws: Workspace, c: LiveClip) -> str | None:
    sub = Workspace(ws.path(c.project))
    pkgs = _read(sub, "package.json", Packages)
    if pkgs is None:
        return None
    for p in pkgs.clips:
        if p.thumbnail:
            return f"{c.project.rstrip('/')}/{p.thumbnail}"
    return None


def live_clips(ws: Workspace) -> list[dict[str, Any]]:
    """Clips made during a live session, each with its sub-project's details."""
    live = _read(ws, "live/clips.json", LiveClips)
    if live is None:
        return []
    out = []
    for c in live.clips:
        item: dict[str, Any] = {"live": c.model_dump(mode="json"), "clip": None}
        if c.video:
            sub = Workspace(ws.path(c.project))
            prefix = c.project.rstrip("/") + "/"
            views = vod_clips(sub, prefix)
            wanted = c.id.split("-")[-1] if c.kind == "final" else None
            match = next((v for v in views if v["id"] == wanted), None) if wanted else None
            item["clip"] = match or (views[0] if views else None)
        out.append(item)
    order = {"manual": 0, "final": 1, "draft": 2}
    out.sort(key=lambda i: (order.get(i["live"]["kind"], 3), -i["live"]["start"]))
    return out


def pending(project_id: str, job: Job) -> dict[str, Any]:
    """A project whose run has started but not yet written its folder."""
    failed = job.status == "failed"
    stages: list[dict[str, Any]] = []
    if failed:
        stages = [
            {
                "name": "ingest.probe",
                "status": "failed",
                "duration_s": None,
                "error": job.error or "failed",
                "warnings": [],
            }
        ]
    source = job.params.get("source")
    return {
        "id": project_id,
        "kind": "live" if job.kind == "live" else "vod",
        "title": source if isinstance(source, str) else project_id,
        "source": source,
        "platform": None,
        "uploader": None,
        "duration": None,
        "created_at": job.created_at,
        "updated_at": None,
        "status": "failed" if failed else "running",
        "clip_count": 0,
        "thumbnail": None,
        "pending": True,
        "stages": stages,
        "source_info": None,
        "facecam": None,
        "clips": [],
        "notes": [],
        "partial_reason": None,
        "llm_ranked": None,
        "run_summary": None,
        "timeline": None,
        "gallery": None,
        "live": None,
    }


def detail(ws: Workspace) -> dict[str, Any] | None:
    """Everything the project page shows."""
    head = summary(ws)
    if head is None:
        return None
    manifest = _read(ws, "manifest.json", Manifest)
    assert manifest is not None
    order = _stage_order()
    names = sorted(manifest.stages, key=lambda n: order.index(n) if n in order else 99)
    stages = [
        {
            "name": n,
            "status": manifest.stages[n].status.value,
            "duration_s": manifest.stages[n].duration_s,
            "error": manifest.stages[n].error,
            "warnings": manifest.stages[n].warnings,
        }
        for n in names
    ]
    source = _read(ws, "source.json", SourceInfo)
    cam = _read(ws, "facecam.json", FacecamInfo)
    rendered = _read(ws, "clips/index.json", RenderedClips)
    sel = _read(ws, "selection.json", Selection)
    summary_path = ws.path("run_summary.json")
    run_summary = None
    if summary_path.exists():
        try:
            run_summary = json.loads(summary_path.read_text())
        except (OSError, ValueError):
            run_summary = None
    data: dict[str, Any] = {
        **head,
        "stages": stages,
        "source_info": None,
        "facecam": None,
        "clips": [],
        "notes": [*(rendered.notes if rendered else []), *(sel.notes if sel else [])],
        "partial_reason": sel.partial_reason if sel else None,
        "llm_ranked": sel.llm_used if sel else None,
        "run_summary": run_summary,
        "timeline": "timeline.html" if ws.path("timeline.html").exists() else None,
        "gallery": "gallery.html" if ws.path("gallery.html").exists() else None,
        "live": None,
    }
    if source is not None:
        data["source_info"] = {
            "title": source.title,
            "input": source.input,
            "platform": source.platform,
            "uploader": source.uploader,
            "duration": source.duration,
            "full_duration": source.full_duration,
            "clip_range": source.clip_range.model_dump() if source.clip_range else None,
            "chapters": len(source.chapters),
            # chat.json is always written (available false when there's no chat).
            "has_chat": source.has_live_chat or _chat_available(ws),
            "download_mode": source.download_mode,
        }
    if cam is not None:
        data["facecam"] = {
            "found": cam.found,
            "source": cam.source,
            "box": cam.box.model_dump() if cam.box else None,
            "confidence": cam.confidence,
            "reason": cam.reason,
            "debug_image": cam.debug_image,
        }
    session = _read(ws, "live/session.json", LiveSession)
    if session is not None:
        live = _read(ws, "live/clips.json", LiveClips)
        best = Workspace(ws.path(BEST_OF))
        data["live"] = {
            "session": session.model_dump(mode="json"),
            "clips": live_clips(ws),
            "spent_usd": live.spent_usd if live else 0.0,
            "windows_done": live.windows_done if live else 0,
            "best_of": vod_clips(best, BEST_OF + "/") if is_project(best.root) else [],
            "best_of_status": (
                overall_status(best.load_manifest()) if is_project(best.root) else None
            ),
        }
    else:
        data["clips"] = vod_clips(ws)
    return data
