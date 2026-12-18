"""What runs inside a job's child process.

It calls the same core functions the CLI uses (:mod:`buckclips.actions`,
:class:`buckclips.live.run.LiveRun`) and reports back over a pipe as small dicts:

- ``{"type": "project", "id": ...}``: the project folder, once known;
- ``{"type": "progress", "stage", "kind", "fraction", "message"}``;
- ``{"type": "log", "level", "text"}``: notes and warnings for the user;
- ``{"type": "live", "session": {...}}`` and ``{"type": "clip", "clip": {...}}``;
- ``{"type": "done", "result": {...}}`` or ``{"type": "error", "message", "hint"}``.

Everything that leaves the process goes through :func:`buckclips.redact.redact`.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

_LIVE_STATUS_EVERY_S = 2.0


class _Out:
    """Thread-safe sender; drops messages once the parent has gone."""

    def __init__(self, conn: Connection) -> None:
        self.conn = conn
        self.lock = threading.Lock()

    def __call__(self, msg: dict[str, Any]) -> None:
        from buckclips.redact import redact_obj

        try:
            with self.lock:
                self.conn.send(redact_obj(msg))
        except (OSError, EOFError, BrokenPipeError):
            pass


def main(
    kind: str,
    params: dict[str, Any],
    project: str | None,
    config_path: str,
    workspace_root: str,
    conn: Connection,
) -> None:
    """Child process entry point (spawned by :class:`buckclips_server.jobs.JobManager`)."""
    if hasattr(os, "setpgrp"):
        # Own process group: cancelling kills FFmpeg/yt-dlp children with us.
        os.setpgrp()
    out = _Out(conn)
    try:
        from buckclips.redact import install_log_redaction

        install_log_redaction()
        result = _dispatch(kind, params, project, config_path, workspace_root, out, conn)
        out({"type": "done", "result": result})
    except BaseException as exc:  # report everything, including KeyboardInterrupt
        out(_error(exc))
    finally:
        with contextlib.suppress(OSError):
            conn.close()


def _error(exc: BaseException) -> dict[str, Any]:
    from buckclips.ingest import IngestError
    from buckclips.pipeline import PipelineError
    from buckclips.redact import redact

    cause = exc.__cause__ if isinstance(exc, PipelineError) else exc
    if isinstance(cause, IngestError):
        return {"type": "error", "message": redact(cause.message), "hint": cause.hint}
    message = str(exc) or type(exc).__name__
    return {"type": "error", "message": redact(message), "hint": None}


def _settings(
    config_path: str, workspace_root: str, overrides: dict[str, Any] | None = None
) -> Any:
    from buckclips.config import deep_merge, load_settings

    base = {"paths": {"workspace_root": workspace_root}}
    merged = deep_merge(base, overrides or {})
    return load_settings(Path(config_path) if config_path else None, merged)


def _progress(out: _Out) -> Any:
    from buckclips.pipeline import ProgressEvent

    def cb(e: ProgressEvent) -> None:
        out(
            {
                "type": "progress",
                "stage": e.stage,
                "kind": e.kind.value,
                "fraction": e.fraction,
                "message": e.message,
            }
        )

    return cb


def _dispatch(
    kind: str,
    params: dict[str, Any],
    project: str | None,
    config_path: str,
    workspace_root: str,
    out: _Out,
    conn: Connection,
) -> dict[str, Any]:
    from buckclips.pipeline import Workspace

    root = Path(workspace_root)
    if kind == "run":
        return _run(params, config_path, workspace_root, out)
    if kind == "live":
        return _live(params, config_path, workspace_root, out, conn)
    if project is None:
        raise ValueError(f"a {kind} job needs a project")
    ws = Workspace(root / project)
    out({"type": "project", "id": project})
    if kind == "render":
        return _render(ws, params, config_path, workspace_root, out)
    if kind == "best_of":
        return _best_of(ws, config_path, workspace_root, out)
    if kind == "clip":
        return _clip(ws, params, config_path, workspace_root)
    raise ValueError(f"unknown job kind: {kind}")


def _run(
    params: dict[str, Any], config_path: str, workspace_root: str, out: _Out
) -> dict[str, Any]:
    from buckclips.actions import open_source, run_overrides, run_source
    from buckclips.config import deep_merge
    from buckclips.pipeline.stages import stages_until

    overrides = run_overrides(
        max_cost=params.get("max_cost"),
        language=params.get("language"),
        max_height=params.get("max_height"),
        preset=params.get("preset"),
        clip_length=params.get("clip_length"),
        long_cuts=params.get("long_cuts"),
        caption_style=params.get("caption_style"),
        safe_zone=params.get("safe_zone"),
        find=params.get("find"),
        from_time=params.get("from_time"),
        to_time=params.get("to_time"),
    )
    # Set by the server itself (plan limits in the hosted product), never by a request.
    overrides = deep_merge(overrides, params.get("settings_overrides") or {})
    settings = _settings(config_path, workspace_root, overrides)
    if params.get("llm") is False:
        settings.detect.rank.enabled = False
    stages = stages_until(params.get("until"))
    chat = params.get("chat_file")
    ws = open_source(
        str(params["source"]),
        settings,
        chat_file=Path(chat) if chat else None,
        facecam=params.get("facecam"),
    )
    out({"type": "project", "id": ws.root.name})
    result = run_source(
        ws, settings, stages, force=bool(params.get("force")), progress=_progress(out)
    )
    meter = result.meter
    return {
        "project": ws.root.name,
        "llm_spent_usd": round(meter.spent_usd, 4) if meter else 0.0,
        "llm_calls": len(meter.records) if meter else 0,
    }


def _render(
    ws: Any, params: dict[str, Any], config_path: str, workspace_root: str, out: _Out
) -> dict[str, Any]:
    from buckclips.actions import rerender

    settings = _settings(config_path, workspace_root)
    rerender(
        ws,
        settings,
        force=bool(params.get("force")),
        facecam=params.get("facecam"),
        progress=_progress(out),
    )
    return {"project": ws.root.name}


def _best_of(ws: Any, config_path: str, workspace_root: str, out: _Out) -> dict[str, Any]:
    from buckclips.actions import best_of

    settings = _settings(config_path, workspace_root)
    project = best_of(
        ws,
        settings,
        progress=_progress(out),
        note=lambda m: out({"type": "log", "level": "info", "text": m}),
    )
    if project is None:
        raise ValueError("nothing was recorded in this session")
    return {"project": ws.root.name, "best_of": project.root.relative_to(ws.root).as_posix()}


def _clip(ws: Any, params: dict[str, Any], config_path: str, workspace_root: str) -> dict[str, Any]:
    from buckclips.actions import clip_finished_session

    settings = _settings(config_path, workspace_root)
    seconds = float(params.get("seconds") or settings.live.manual_clip_s)
    made = clip_finished_session(ws, settings, seconds)
    if made is None or made.video is None:
        raise ValueError("nothing was recorded to clip")
    return {"project": ws.root.name, "clip": made.model_dump(mode="json")}


def _live(
    params: dict[str, Any], config_path: str, workspace_root: str, out: _Out, conn: Connection
) -> dict[str, Any]:
    from buckclips.live.run import LiveOptions, LiveRun
    from buckclips.media import find_tools
    from buckclips.models import LiveClip, LiveSession

    overrides: dict[str, Any] = {}
    if params.get("max_height"):
        overrides["ingest"] = {"max_height": params["max_height"]}
    if params.get("language"):
        overrides["transcribe"] = {"language": str(params["language"]).strip().lower()}
    settings = _settings(config_path, workspace_root, overrides)
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    last_status = [0.0]

    def on_status(s: LiveSession) -> None:
        now = time.monotonic()
        if now - last_status[0] >= _LIVE_STATUS_EVERY_S or s.status not in ("recording",):
            last_status[0] = now
            out({"type": "live", "session": s.model_dump(mode="json")})

    def on_clip(c: LiveClip) -> None:
        out({"type": "clip", "clip": c.model_dump(mode="json")})

    def on_message(level: str, text: str) -> None:
        out({"type": "log", "level": level, "text": text})

    options = LiveOptions(
        source=params.get("url") or None,
        obs=bool(params.get("obs")),
        minutes=params.get("minutes"),
        chat=params.get("chat") or None,
        no_chat=bool(params.get("no_chat")),
        no_clips=bool(params.get("no_clips")),
        facecam=params.get("facecam") or None,
    )
    run = LiveRun(
        settings, tools, options, on_status=on_status, on_clip=on_clip, on_message=on_message
    )
    ws = run.prepare()
    out({"type": "project", "id": ws.root.name})
    if run.found is not None:
        on_message(
            "info",
            f"Live: {run.found.title}" + (f" ({run.found.channel})" if run.found.channel else ""),
        )
    if options.obs:
        on_message(
            "info",
            "In OBS: Settings → Stream → Service Custom, Server "
            f"rtmp://127.0.0.1:{settings.live.rtmp_port}/live, Stream Key stream. "
            "Then Start Streaming.",
        )
    run.start()

    def commands() -> None:
        # The server's "stop" and "clip that!" buttons arrive here.
        while True:
            try:
                cmd = conn.recv()
            except (EOFError, OSError):
                run.stop()
                return
            if cmd.get("cmd") == "stop":
                run.stop()
                if cmd.get("skip_review"):
                    run.abort_review()
            elif cmd.get("cmd") == "clip":
                seconds = cmd.get("seconds") or settings.live.manual_clip_s
                if run.request_clip(seconds):
                    on_message("info", f"Clipping the last {seconds:g} s…")
                else:
                    on_message("warning", "Clips aren't being made in this session.")

    threading.Thread(target=commands, name="live-commands", daemon=True).start()
    while not run.wait(0.5):
        pass
    run.end_recording()
    if run.reviewing():
        on_message("info", "Reviewing the last stretch of the stream for clips…")
    session = run.finish()
    if session is None:
        raise RuntimeError("the recorder did not finish cleanly")
    out({"type": "live", "session": session.model_dump(mode="json")})
    return {
        "project": ws.root.name,
        "end_reason": session.end_reason,
        "recorded_s": session.recorded_s,
    }
