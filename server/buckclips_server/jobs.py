"""The job queue: a job store, worker lanes and one child process per job.

ADR 0028. Heavy work (downloads, transcription, FFmpeg) runs in a child process so
it can be cancelled for real (the whole process group is killed, FFmpeg and yt-dlp
included) and a crash in a native library can't take the server down.

Two lanes run side by side, one job each:

- ``live``: live sessions, which last as long as the stream;
- ``work``: everything else (runs, re-renders, best-of, manual clips), in order.

Everything goes through a :class:`JobStore`: jobs, their events (progress, messages,
clips) and commands sent to running jobs (cancel, live "stop" and "clip that!"). The
local server uses :class:`SQLiteJobStore` in one process; the hosted product (ADR
0029) plugs in a Postgres store and runs :class:`JobManager` in separate worker
processes, with the API reading the same tables. Nothing else is shared between them.
"""

from __future__ import annotations

import contextlib
import json
import logging
import multiprocessing as mp
import os
import signal
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, Literal, Protocol

log = logging.getLogger(__name__)

JobKind = Literal["run", "render", "best_of", "live", "clip"]
JobStatus = Literal["queued", "running", "done", "failed", "cancelled"]
JOB_KINDS: tuple[str, ...] = ("run", "render", "best_of", "live", "clip")
FINAL: tuple[str, ...] = ("done", "failed", "cancelled")
LOCAL_OWNER = "local"

_KILL_GRACE_S = 5.0
_PROGRESS_EVERY_S = 0.4  # progress events per job are thinned to this rate
_COMMAND_POLL_S = 0.5
_KEEP_EVENTS_DAYS = 3


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def lane_of(kind: str) -> str:
    return "live" if kind == "live" else "work"


def lane_kinds(lane: str) -> tuple[str, ...]:
    return ("live",) if lane == "live" else tuple(k for k in JOB_KINDS if k != "live")


@dataclass
class Job:
    """A job as stored and shown in the API."""

    id: str
    kind: str
    params: dict[str, Any]
    status: str
    owner: str = LOCAL_OWNER
    project: str | None = None
    created_at: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    hint: str | None = None
    progress: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "params": self.params,
            "status": self.status,
            "project": self.project,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "hint": self.hint,
            "progress": self.progress,
            "result": self.result,
        }


class JobStore(Protocol):
    """Where jobs, their events and their commands live (SQLite or Postgres)."""

    def add(
        self, kind: str, params: dict[str, Any], project: str | None, owner: str = LOCAL_OWNER
    ) -> Job: ...

    def get(self, job_id: str) -> Job | None: ...

    def list_jobs(
        self,
        limit: int = 50,
        project: str | None = None,
        owner: str | None = None,
        active_only: bool = False,
    ) -> list[Job]: ...

    def claim(self, lane: str) -> Job | None:
        """Take the oldest queued job of a lane and mark it running (atomically)."""
        ...

    def update(self, job_id: str, **fields: Any) -> None: ...

    def fail_interrupted(self) -> list[Job]:
        """Mark jobs left running by a crash or restart as failed; return them."""
        ...

    def add_event(self, job_id: str, event: dict[str, Any]) -> int: ...

    def events_since(self, job_id: str, seq: int) -> list[tuple[int, dict[str, Any]]]: ...

    def last_event(self, owner: str | None = None) -> int:
        """The newest event id (of an owner's jobs): changes whenever any job does."""
        ...

    def add_command(self, job_id: str, command: dict[str, Any]) -> None: ...

    def take_commands(self, job_id: str) -> list[dict[str, Any]]: ...

    def prune(self) -> None:
        """Forget old events and commands."""
        ...


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        params TEXT NOT NULL,
        status TEXT NOT NULL,
        owner TEXT NOT NULL DEFAULT 'local',
        project TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        error TEXT,
        hint TEXT,
        progress TEXT,
        result TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS job_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        owner TEXT NOT NULL DEFAULT 'local',
        at TEXT NOT NULL,
        data TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS job_events_job ON job_events (job_id, id)",
    """CREATE TABLE IF NOT EXISTS job_commands (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        data TEXT NOT NULL
    )""",
)


class SQLiteJobStore:
    """Jobs in SQLite (``<workspace root>/.buckclips/jobs.sqlite``).

    One connection per call keeps it safe across threads; WAL mode lets the API read
    while a job writes events.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._claim_lock = threading.Lock()
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            for stmt in _SCHEMA:
                db.execute(stmt)
            cols = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
            if "owner" not in cols:  # a store from before owners existed
                db.execute("ALTER TABLE jobs ADD COLUMN owner TEXT NOT NULL DEFAULT 'local'")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs (status, kind)")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_project ON jobs (project)")

    @contextlib.contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _job(row: sqlite3.Row) -> Job:
        return Job(
            id=row["id"],
            kind=row["kind"],
            params=json.loads(row["params"]),
            status=row["status"],
            owner=row["owner"],
            project=row["project"],
            created_at=row["created_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            error=row["error"],
            hint=row["hint"],
            progress=json.loads(row["progress"] or "{}"),
            result=json.loads(row["result"] or "{}"),
        )

    def add(
        self, kind: str, params: dict[str, Any], project: str | None, owner: str = LOCAL_OWNER
    ) -> Job:
        job = Job(
            id=uuid.uuid4().hex[:12],
            kind=kind,
            params=params,
            status="queued",
            owner=owner,
            project=project,
            created_at=_now(),
        )
        with self._db() as db:
            db.execute(
                "INSERT INTO jobs (id, kind, params, status, owner, project, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (job.id, kind, json.dumps(params), "queued", owner, project, job.created_at),
            )
        return job

    def get(self, job_id: str) -> Job | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def list_jobs(
        self,
        limit: int = 50,
        project: str | None = None,
        owner: str | None = None,
        active_only: bool = False,
    ) -> list[Job]:
        where: list[str] = []
        args: list[Any] = []
        if project is not None:
            where.append("project = ?")
            args.append(project)
        if owner is not None:
            where.append("owner = ?")
            args.append(owner)
        if active_only:
            where.append("status IN ('queued', 'running')")
        query = "SELECT * FROM jobs" + (" WHERE " + " AND ".join(where) if where else "")
        query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        with self._db() as db:
            rows = db.execute(query, (*args, limit)).fetchall()
        return [self._job(r) for r in rows]

    def claim(self, lane: str) -> Job | None:
        kinds = lane_kinds(lane)
        marks = ",".join("?" * len(kinds))
        with self._claim_lock:
            for _attempt in range(5):
                with self._db() as db:
                    row = db.execute(
                        f"SELECT * FROM jobs WHERE status = 'queued' AND kind IN ({marks}) "
                        "ORDER BY created_at, rowid LIMIT 1",
                        kinds,
                    ).fetchone()
                    if row is None:
                        return None
                    started = _now()
                    # Conditional, so when two processes share this store (`buckclips
                    # serve` and `buckclips mcp`), only one of them takes the job.
                    cur = db.execute(
                        "UPDATE jobs SET status = 'running', started_at = ? "
                        "WHERE id = ? AND status = 'queued'",
                        (started, row["id"]),
                    )
                if cur.rowcount == 1:
                    job = self._job(row)
                    job.status, job.started_at = "running", started
                    return job
        return None

    def update(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        for key in ("progress", "result", "params"):
            if key in fields and not isinstance(fields[key], str):
                fields[key] = json.dumps(fields[key])
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._db() as db:
            db.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))

    def fail_interrupted(self) -> list[Job]:
        stuck = [j for j in self.list_jobs(500) if j.status == "running"]
        with self._db() as db:
            db.execute(
                "UPDATE jobs SET status = 'failed', error = ?, finished_at = ? "
                "WHERE status = 'running'",
                ("interrupted: the server stopped while this job was running", _now()),
            )
        return stuck

    def add_event(self, job_id: str, event: dict[str, Any]) -> int:
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO job_events (job_id, owner, at, data) "
                "SELECT ?, owner, ?, ? FROM jobs WHERE id = ?",
                (job_id, _now(), json.dumps(event), job_id),
            )
            return int(cur.lastrowid or 0)

    def events_since(self, job_id: str, seq: int) -> list[tuple[int, dict[str, Any]]]:
        with self._db() as db:
            rows = db.execute(
                "SELECT id, data FROM job_events WHERE job_id = ? AND id > ? ORDER BY id",
                (job_id, seq),
            ).fetchall()
        return [(int(r["id"]), json.loads(r["data"])) for r in rows]

    def last_event(self, owner: str | None = None) -> int:
        with self._db() as db:
            if owner is None:
                row = db.execute("SELECT MAX(id) AS m FROM job_events").fetchone()
            else:
                row = db.execute(
                    "SELECT MAX(id) AS m FROM job_events WHERE owner = ?", (owner,)
                ).fetchone()
        return int(row["m"] or 0)

    def add_command(self, job_id: str, command: dict[str, Any]) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO job_commands (job_id, data) VALUES (?, ?)",
                (job_id, json.dumps(command)),
            )

    def take_commands(self, job_id: str) -> list[dict[str, Any]]:
        with self._db() as db:
            rows = db.execute(
                "SELECT id, data FROM job_commands WHERE job_id = ? ORDER BY id", (job_id,)
            ).fetchall()
            if rows:
                db.execute(
                    f"DELETE FROM job_commands WHERE id IN ({','.join('?' * len(rows))})",
                    [r["id"] for r in rows],
                )
        return [json.loads(r["data"]) for r in rows]

    def prune(self) -> None:
        cutoff = (datetime.now(UTC) - timedelta(days=_KEEP_EVENTS_DAYS)).isoformat()
        with self._db() as db:
            db.execute(
                "DELETE FROM job_events WHERE job_id IN (SELECT id FROM jobs WHERE "
                "status IN ('done', 'failed', 'cancelled') AND finished_at < ?)",
                (cutoff,),
            )
            db.execute(
                "DELETE FROM job_commands WHERE job_id IN (SELECT id FROM jobs WHERE "
                "status IN ('done', 'failed', 'cancelled'))"
            )


#: Where an owner's projects live (the local server: the workspace root itself).
Spaces = Callable[[str], Path]


@dataclass
class _Running:
    job: Job
    process: Any  # multiprocessing.process.BaseProcess
    conn: Connection
    cancelled: bool = False


class JobManager:
    """Takes queued jobs from the store and runs each in a child process.

    Args:
        store: The job store.
        spaces: Maps a job's owner to the folder its projects live in.
        config_path: Project config file passed to every job.
        lanes: The lanes this manager works on (a hosted worker may run only one).
        on_finished: Called with every job once it has ended (e.g. to record usage).
    """

    def __init__(
        self,
        store: JobStore,
        *,
        spaces: Spaces,
        config_path: Path | None = None,
        lanes: tuple[str, ...] = ("live", "work"),
        on_finished: Callable[[Job], None] | None = None,
    ) -> None:
        self.store = store
        self.on_finished = on_finished
        self.spaces = spaces
        self.config_path = config_path
        self.lanes = lanes
        self._running: dict[str, _Running] = {}
        self._lock = threading.Lock()
        self._wake = {lane: threading.Event() for lane in lanes}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last_progress: dict[str, float] = {}

    # --- lifecycle ----------------------------------------------------------------

    def start(self, *, recover: bool = True) -> None:
        """Start the lanes.

        ``recover`` marks jobs a previous run left running as failed; only the process
        that owns every worker should do that.
        """
        if recover:
            for job in self.store.fail_interrupted():
                log.info("job %s was interrupted by a restart", job.id)
                self._release_project(job, "failed")
                self.store.add_event(job.id, {"type": "status", "status": "failed"})
        with contextlib.suppress(Exception):
            self.store.prune()
        for lane in self.lanes:
            t = threading.Thread(target=self._lane, args=(lane,), name=f"jobs-{lane}", daemon=True)
            t.start()
            self._threads.append(t)

    def shutdown(self, timeout: float = 10.0) -> None:
        """Stop taking jobs and end the running ones (live sessions stop cleanly)."""
        self._stop.set()
        for ev in self._wake.values():
            ev.set()
        with self._lock:
            running = list(self._running.values())
        for r in running:
            if r.job.kind == "live":
                self._forward(r, {"cmd": "stop"})
            else:
                self._kill(r)
        deadline = time.monotonic() + timeout
        for r in running:
            r.process.join(max(0.1, deadline - time.monotonic()))
            if r.process.is_alive():
                self._kill(r)
        for t in self._threads:
            t.join(2)

    # --- requests (any process) ------------------------------------------------------

    def submit(
        self,
        kind: str,
        params: dict[str, Any],
        project: str | None = None,
        owner: str = LOCAL_OWNER,
    ) -> Job:
        if kind not in JOB_KINDS:
            raise ValueError(f"unknown job kind: {kind}")
        job = self.store.add(kind, params, project, owner)
        self.store.add_event(job.id, {"type": "status", "status": "queued"})
        wake = self._wake.get(lane_of(kind))
        if wake is not None:
            wake.set()
        return job

    def cancel(self, job_id: str) -> bool:
        """Cancel a queued job, or ask the worker to kill a running one."""
        job = self.store.get(job_id)
        if job is None or job.status in FINAL:
            return False
        if job.status == "queued":
            self.store.update(job_id, status="cancelled", finished_at=_now())
            self.store.add_event(job_id, {"type": "status", "status": "cancelled"})
            return True
        self.store.add_command(job_id, {"cmd": "cancel"})
        return True

    def send(self, job_id: str, command: dict[str, Any]) -> bool:
        """Send a command to a running job (live: ``stop``, ``clip``)."""
        job = self.store.get(job_id)
        if job is None or job.status != "running":
            return False
        self.store.add_command(job_id, command)
        return True

    def running_for(
        self, project: str, kind: str | None = None, owner: str | None = None
    ) -> Job | None:
        """The running job for a project, if any."""
        for job in self.store.list_jobs(20, project, owner, active_only=True):
            if job.status == "running" and (kind is None or job.kind == kind):
                return job
        return None

    # --- workers --------------------------------------------------------------------

    def _lane(self, lane: str) -> None:
        while not self._stop.is_set():
            try:
                job = self.store.claim(lane)
            except Exception:
                log.exception("could not read the job store")
                job = None
            if job is None:
                self._wake[lane].wait(1.0)
                self._wake[lane].clear()
                continue
            try:
                self._run(job)
            except Exception as exc:  # never let one job kill the lane
                log.exception("job %s crashed the runner", job.id)
                self.store.update(
                    job.id, status="failed", error=f"runner error: {exc}", finished_at=_now()
                )
                self.store.add_event(job.id, {"type": "status", "status": "failed"})

    def _event(self, job: Job, msg: dict[str, Any]) -> None:
        """Store an event, thinning out the many small progress updates."""
        if msg.get("type") == "progress" and msg.get("kind") == "progress":
            now = time.monotonic()
            if now - self._last_progress.get(job.id, 0.0) < _PROGRESS_EVERY_S:
                return
            self._last_progress[job.id] = now
        self.store.add_event(job.id, msg)

    def _run(self, job: Job) -> None:
        from buckclips_server import worker

        space = self.spaces(job.owner)
        space.mkdir(parents=True, exist_ok=True)
        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe()
        process = ctx.Process(
            target=worker.main,
            args=(
                job.kind,
                job.params,
                job.project,
                str(self.config_path or ""),
                str(space),
                child,
            ),
            name=f"buckclips-job-{job.id}",
            daemon=False,  # it starts its own children (FFmpeg, multiprocessing)
        )
        self.store.add_event(job.id, {"type": "status", "status": "running"})
        process.start()
        child.close()
        running = _Running(job, process, parent)
        with self._lock:
            self._running[job.id] = running
        final: dict[str, Any] | None = None
        progress: dict[str, Any] = {}
        last_save = last_cmd = 0.0
        saved_stage: object = None
        try:
            while True:
                now = time.monotonic()
                if now - last_cmd >= _COMMAND_POLL_S:
                    last_cmd = now
                    for cmd in self.store.take_commands(job.id):
                        if cmd.get("cmd") == "cancel":
                            running.cancelled = True
                            self._kill(running)
                        else:
                            self._forward(running, cmd)
                try:
                    if not parent.poll(0.25):
                        if not process.is_alive():
                            break
                        continue
                    msg = parent.recv()
                except (EOFError, OSError):
                    break
                kind = msg.get("type")
                if kind == "project":
                    job.project = msg["id"]
                    self.store.update(job.id, project=msg["id"])
                elif kind in ("done", "error"):
                    final = msg
                elif kind == "progress":
                    progress = {k: msg.get(k) for k in ("stage", "kind", "fraction", "message")}
                elif kind == "live":
                    progress = {"live": msg.get("session")}
                self._event(job, msg)
                # A step starting or ending is always saved; only progress *within* a
                # step is throttled. Throttling everything dropped "AI ranking
                # started" when it came within a second of the step before, and the
                # sidebar showed the old step until the next save.
                step_change = kind == "progress" and (
                    msg.get("kind") != "progress" or msg.get("stage") != saved_stage
                )
                if progress and (step_change or now - last_save > 1.0):
                    self.store.update(job.id, progress=progress)
                    last_save = now
                    saved_stage = msg.get("stage") if kind == "progress" else saved_stage
            process.join(_KILL_GRACE_S)
            if process.is_alive():
                self._kill(running)
                process.join(_KILL_GRACE_S)
        finally:
            with self._lock:
                self._running.pop(job.id, None)
            self._last_progress.pop(job.id, None)
            parent.close()
        fields: dict[str, Any] = {"finished_at": _now()}
        if progress:
            fields["progress"] = progress
        if running.cancelled:
            fields["status"] = "cancelled"
        elif final is not None and final.get("type") == "done":
            fields |= {"status": "done", "result": final.get("result") or {}}
        elif final is not None:
            fields |= {"status": "failed", "error": final.get("message"), "hint": final.get("hint")}
        else:
            error = f"the job process ended unexpectedly (exit code {process.exitcode})"
            fields |= {"status": "failed", "error": error}
        if fields["status"] != "done":
            self._release_project(job, fields["status"])
        self.store.update(job.id, **fields)
        self.store.add_event(job.id, {"type": "status", "status": fields["status"]})
        if self.on_finished is not None:
            ended = self.store.get(job.id)
            if ended is not None:
                try:
                    self.on_finished(ended)
                except Exception:  # bookkeeping must not stop the queue
                    log.exception("on_finished failed for job %s", job.id)

    @staticmethod
    def _forward(r: _Running, cmd: dict[str, Any]) -> None:
        with contextlib.suppress(OSError, EOFError, BrokenPipeError):
            r.conn.send(cmd)

    def _release_project(self, job: Job, status: str) -> None:
        """A killed job can't tidy its manifest: mark its running stages as failed."""
        from buckclips.pipeline import Workspace, mark_interrupted

        if not job.project:
            return
        root = self.spaces(job.owner) / job.project
        if (root / "manifest.json").is_file():
            reason = "cancelled" if status == "cancelled" else "interrupted"
            try:
                mark_interrupted(Workspace(root), reason)
            except Exception:  # a broken manifest must not stop the queue
                log.exception("could not tidy %s after job %s", root, job.id)

    @staticmethod
    def _kill(r: _Running) -> None:
        """End a job's whole process group (FFmpeg, yt-dlp, … with it)."""
        pid = r.process.pid
        if pid is None:
            return
        if hasattr(os, "killpg"):
            for sig in (signal.SIGTERM, signal.SIGKILL):
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(pid, sig)
                r.process.join(_KILL_GRACE_S if sig == signal.SIGTERM else 1)
                if not r.process.is_alive():
                    return
        else:  # Windows: no process groups here; end the job process itself
            r.process.terminate()
            r.process.join(_KILL_GRACE_S)
            if r.process.is_alive():
                r.process.kill()
