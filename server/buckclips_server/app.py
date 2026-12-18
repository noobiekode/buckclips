"""The FastAPI application: ``/api/v1`` plus the built web UI (ADR 0014, 0028, 0029).

Locally it is bound to 127.0.0.1. Requests whose ``Host`` isn't this machine are
refused (DNS rebinding), and so are state-changing requests from another origin (a
web page the user happens to have open must not start jobs or read files here).

The hosted product builds the same app with :class:`AppOptions`: its own job store,
an owner resolver (who is signed in), per-owner project folders, its public hosts
and extra routers. Every route below works per owner; locally the owner is ``local``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

import buckclips
from buckclips.autopilot import (
    LiveNow,
    Video,
    Watch,
    WatchStore,
    feed_urls,
    live_url,
    new_watch_id,
)
from buckclips.config import CaptionStyleName, SafeZoneName, Settings, load_settings
from buckclips.ingest.errors import IngestError
from buckclips.models import CaptionLook, CaptionPlan, EditPlan, Word
from buckclips.pipeline import Workspace
from buckclips.render.captions import SAFE_ZONES
from buckclips_server import projects
from buckclips_server.autopilot import AutopilotScheduler
from buckclips_server.jobs import (
    FINAL,
    LOCAL_OWNER,
    Job,
    JobManager,
    JobStore,
    SQLiteJobStore,
)

log = logging.getLogger(__name__)

API = "/api/v1"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]", "::1"})
UPLOADS = "uploads"  # inside an owner's space; never a project (no manifest)
VIDEO_SUFFIXES = frozenset(
    {".mp4", ".mkv", ".mov", ".webm", ".flv", ".ts", ".m4v", ".avi", ".mpg", ".mpeg"}
)
_SSE_POLL_S = 0.3
_DOCTOR_TTL_S = 120.0
_UPLOAD_CHUNK = 1024 * 1024

Scope = MutableMapping[str, Any]
ASGIApp = Callable[[Scope, Any, Any], Awaitable[None]]
OwnerResolver = Callable[[Request], Awaitable[str] | str]


# --- request bodies --------------------------------------------------------------


class KeyBody(BaseModel):
    value: str = Field(min_length=8, max_length=400)


class AlertBody(BaseModel):
    """Values for one alert channel, keyed by environment variable name."""

    values: dict[str, str] = Field(max_length=4)


_MODEL = r"^[A-Za-z0-9][A-Za-z0-9._:/@~-]{2,120}$"


class ModelsBody(BaseModel):
    """A whole-provider preset, and/or the model for single roles."""

    preset: str | None = None
    bulk: str | None = Field(None, pattern=_MODEL)
    rank: str | None = Field(None, pattern=_MODEL)
    vision: str | None = Field(None, pattern=_MODEL)
    package: str | None = Field(None, pattern=_MODEL)
    # Where local models run (Ollama, LM Studio, …); "" = the usual address.
    api_base: str | None = Field(None, pattern=r"^(|https?://[A-Za-z0-9.\-\[\]:]+(/[\w./~-]*)?)$")
    # The kind of server api_base is, so it never redirects the other kind.
    api_base_kind: Literal["ollama", "openai"] | None = None


_PING_PROMPT = 'Reply with the JSON object {"ok": true} only.'


class LocalModelsBody(BaseModel):
    kind: Literal["ollama", "openai"] = "ollama"
    api_base: str = Field("", pattern=r"^(|https?://[A-Za-z0-9.\-\[\]:]+(/[\w./~-]*)?)$")


class LocalTestBody(BaseModel):
    model: str = Field(pattern=_MODEL)
    api_base: str | None = Field(None, pattern=r"^(|https?://[A-Za-z0-9.\-\[\]:]+(/[\w./~-]*)?)$")


def write_user_models(path: Path | None, models: dict[str, str], section: str = "models") -> None:
    """Set entries of one table (``[models]`` by default) in the user config file,
    keeping its comments."""
    import tomlkit

    from buckclips.config import default_user_config_path

    path = path or default_user_config_path()
    doc = tomlkit.parse(path.read_text()) if path.is_file() else tomlkit.document()
    table = doc.get(section)
    if table is None:
        table = tomlkit.table()
        doc[section] = table
    for key, value in models.items():
        table[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tomlkit.dumps(doc))


class AgentTestBody(BaseModel):
    """Which MCP connection Settings → AI agents should try."""

    transport: Literal["stdio", "http"] = "stdio"


class CaptionsBody(BaseModel):
    """Caption settings the app can change; saved in the user config file."""

    safe_zone: SafeZoneName


class RunRequest(BaseModel):
    """Start (or continue) a run on a URL, an uploaded file or a local file."""

    source: str = Field(min_length=1, description="Video URL, upload id or local path.")
    until: str | None = Field(None, description="Stop after this stage.")
    force: bool = Field(False, description="Re-run every stage even when cached.")
    llm: bool = Field(True, description="Use the LLM to rank clips (when a key is set).")
    max_cost: float | None = Field(None, ge=0, description="LLM spend cap in USD (0 = no cap).")
    language: str | None = Field(None, max_length=12, description="Spoken language code.")
    max_height: int | None = Field(None, ge=144, le=4320)
    facecam: str | None = Field(None, description="x,y,w,h | none | auto")
    chat_file: str | None = Field(None, description="Chat replay file on this computer.")
    preset: str | None = Field(None, max_length=40, description="Game/genre weight preset.")
    clip_length: Literal["auto", "short", "medium", "long"] | None = None
    long_cuts: bool | None = Field(None, description="Also make 5-10 min long cuts.")
    #: A caption look, or "none" for no captions.
    caption_style: CaptionStyleName | Literal["none"] | None = None
    safe_zone: SafeZoneName | None = Field(
        None, description="Keep captions clear of these apps' buttons (shorts)."
    )
    find: str | None = Field(
        None,
        max_length=300,
        description='A moment to look for first, in your words ("when I clutch the 1v4").',
    )
    from_time: str | None = Field(
        None, max_length=16, description="Only clip from here on: 1:20:00, 80:00 or seconds."
    )
    to_time: str | None = Field(None, max_length=16, description="Only clip up to here.")


class LiveRequest(BaseModel):
    """Start a live session."""

    url: str | None = Field(None, description="Live URL (YouTube Live, Twitch).")
    obs: bool = Field(False, description="Record what OBS streams to this computer.")
    minutes: float | None = Field(None, gt=0, description="Stop after this much stream.")
    chat: str | None = None
    no_chat: bool = False
    no_clips: bool = False
    max_height: int | None = Field(None, ge=144, le=4320)
    language: str | None = Field(
        None, max_length=12, description="Spoken language, e.g. hi (detection can miss it)."
    )
    facecam: str | None = Field(
        None, max_length=60, description="The facecam as fractions x,y,w,h, or none."
    )


class RenderRequest(BaseModel):
    force: bool = False
    facecam: str | None = None


class ClipRequest(BaseModel):
    seconds: float | None = Field(None, ge=5, le=600)


class StopRequest(BaseModel):
    skip_review: bool = False


class WatchOptions(BaseModel):
    """Clip options an Autopilot watch uses for every new video (as in RunRequest)."""

    preset: str | None = Field(None, max_length=40)
    clip_length: Literal["auto", "short", "medium", "long"] | None = None
    caption_style: CaptionStyleName | Literal["none"] | None = None
    safe_zone: SafeZoneName | None = Field(
        None, description="Keep captions clear of these apps' buttons (shorts)."
    )
    llm: bool = True
    max_cost: float | None = Field(None, ge=0)
    language: str | None = Field(None, max_length=12)
    long_cuts: bool | None = None
    find: str | None = Field(None, max_length=300, description="A moment to look for first.")


class WatchCreate(BaseModel):
    """Start watching a channel."""

    url: str = Field(min_length=8, max_length=500, description="Channel or playlist link.")
    options: WatchOptions = Field(default_factory=WatchOptions)
    every_min: int = Field(30, ge=10, le=24 * 60, description="Minutes between checks.")
    backfill: int = Field(0, ge=0, le=3, description="Also clip this many of the newest now.")
    live: bool = Field(False, description="Start a live session when the channel goes live.")


class WatchUpdate(BaseModel):
    enabled: bool | None = None
    every_min: int | None = Field(None, ge=10, le=24 * 60)
    options: WatchOptions | None = None
    live: bool | None = None


class PlanEdit(BaseModel):
    """The editable parts of an edit plan (the rest is kept as is)."""

    start: float | None = Field(None, ge=0)
    end: float | None = Field(None, gt=0)
    title: str | None = Field(None, max_length=300)
    caption: str | None = Field(None, max_length=5000)
    hashtags: list[str] | None = Field(None, max_length=40)
    hook: str | None = Field(None, max_length=120, description="Line shown at the top.")
    caption_style: CaptionStyleName | Literal["default"] | None = None
    caption_look: CaptionLook | None = Field(
        None, description="Your font, colours and size on top of the style; {} clears them."
    )
    layout: Literal["fit", "crop", "stacked", "inset", "blur", "split"] | None = None
    cam_position: Literal["top", "bottom", "top_left", "top_right"] | None = Field(
        None, description="Stacked: top or bottom. Inset: top, top_left or top_right."
    )
    cam_shape: Literal["rect", "circle"] | None = Field(None, description="Inset cam shape.")
    crop_follow: Literal["speaker", "action"] | None = Field(
        None,
        description="Track the crop again: follow whoever is talking (a full-frame crop "
        "that cuts between people) or the action. Takes a few seconds.",
    )


class CaptionsForAll(BaseModel):
    """One caption style and look for every clip of a project."""

    caption_style: CaptionStyleName | Literal["default"] | None = None
    caption_look: CaptionLook | None = None


# --- options ------------------------------------------------------------------------


async def local_owner(_request: Request) -> str:
    return LOCAL_OWNER


@dataclass
class AppOptions:
    """How to build the app. The defaults are the local, single-user server.

    Attributes:
        config_path: Project config file (as ``buckclips --config``).
        workspace_root: Where projects live; defaults to ``paths.workspace_root``.
        ui_dir: Built UI to serve; found automatically when None.
        extra_origins: Origins allowed to change things besides the server's own
            (e.g. ``http://localhost:3000`` for the UI's dev server).
        start_jobs: Run the job workers in this process (the hosted API doesn't).
        store: Job store; SQLite in the workspace root when None.
        spaces: OwnerDep → their projects folder; the workspace root itself when None.
        owner: Resolves the current owner from a request (raise 401 when signed out).
        hosts: Host names this server answers to; None = this machine only.
        allow_local_paths: Accept local file paths as sources (local server only).
        allow_live: Offer live sessions (recording needs a long-running worker).
        max_upload_bytes: Largest accepted upload.
        routers: Extra routers to include (accounts, billing, …).
        mutate_run: Called with (owner, run params) before a run is queued; may raise
            HTTPException (quotas) or adjust the params (spend caps).
        check_url: Called with every source URL before a run is queued; raise
            HTTPException to refuse it (the hosted edition blocks internal addresses).
        allow_autopilot: Watch channels and clip new videos on a schedule.
        features: Extra flags for ``/health`` (e.g. ``{"accounts": True}``) so the UI
            shows sign-in and plan screens.
    """

    config_path: Path | None = None
    #: The user config file Settings writes to; the platform default when None.
    user_config: Path | None = None
    workspace_root: Path | None = None
    ui_dir: Path | None = None
    extra_origins: tuple[str, ...] = ()
    start_jobs: bool = True
    store: JobStore | None = None
    spaces: Callable[[str], Path] | None = None
    owner: OwnerResolver = local_owner
    hosts: frozenset[str] | None = None
    allow_local_paths: bool = True
    allow_live: bool = True
    max_upload_bytes: int = 50 * 1024**3
    routers: Sequence[APIRouter] = field(default_factory=tuple)
    mutate_run: Callable[[str, dict[str, Any]], None] | None = None
    check_url: Callable[[str], None] | None = None
    #: Offer Autopilot; its schedule runs in this process when ``start_jobs`` is on.
    allow_autopilot: bool = True
    features: dict[str, Any] = field(default_factory=dict)
    #: Where the app is reached, for links in alerts (``buckclips serve`` sets it).
    app_url: str | None = None
    #: A secret every request must carry (a per-launch token set by whoever
    #: started the server): as the launch cookie, or ``Authorization: Bearer``. None = not needed.
    launch_token: str | None = None
    #: Serve MCP over Streamable HTTP at ``/mcp`` (``buckclips serve --mcp``), behind
    #: the same Host/Origin checks. Local server only: its tools see local paths.
    mcp_http: bool = False


async def current_owner(request: Request) -> str:
    """Who is asking: the app's owner resolver (``local`` on the local server)."""
    state: ServerState = request.app.state.buckclips
    got = state.opts.owner(request)
    if asyncio.iscoroutine(got):
        return str(await got)
    return str(got)


OwnerDep = Annotated[str, Depends(current_owner)]


# --- security ----------------------------------------------------------------------


class HostAndOrigin:
    """Refuse unknown Host headers and cross-origin state changes (ASGI middleware)."""

    def __init__(
        self, app: ASGIApp, hosts: frozenset[str] = LOCAL_HOSTS, extra_origins: tuple[str, ...] = ()
    ) -> None:
        self.app = app
        self.hosts = hosts
        self.extra_origins = {o.rstrip("/") for o in extra_origins}

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        bracketed = host.startswith("[")
        hostname = host.split("]")[0] + "]" if bracketed else host.rsplit(":", 1)[0]
        if hostname.lower() not in self.hosts:
            await _deny(send, "This server doesn't answer to that host name.")
            return
        origin = headers.get("origin")
        method = scope.get("method", "GET")
        if origin and method not in ("GET", "HEAD", "OPTIONS"):
            own = {f"http://{host}", f"https://{host}"}
            if origin.rstrip("/") not in own | self.extra_origins:
                await _deny(send, "Cross-origin requests can't change anything here.")
                return
        await self.app(scope, receive, send)


async def _deny(send: Any, message: str, status: int = 403) -> None:
    body = json.dumps({"detail": message}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


#: Where a launcher opens the browser: it hands over the token once, gets the
#: launch cookie and is sent on to the UI.
LAUNCH_PATH = "/_launch"
LAUNCH_COOKIE = "buckclips_launch"


class LaunchToken:
    """Require a per-launch token on every request (ASGI middleware).

    Host/Origin checks stop web pages, but any program on this machine can still call
    127.0.0.1. A launcher can make a random token per launch, so only its own window
    (and whoever it gives the token to) can use the server it started. The window
    gets the token once at ``/_launch?token=…`` and from then on sends an HttpOnly,
    SameSite=Strict cookie, which ``fetch``, ``EventSource`` and ``<video>`` all
    include on their own; scripts send ``Authorization: Bearer <token>``.
    """

    def __init__(self, app: ASGIApp, token: str) -> None:
        if len(token) < 16:
            raise ValueError("the launch token must be at least 16 characters")
        self.app = app
        self.token = token

    def _ok(self, given: str | None) -> bool:
        import hmac

        return given is not None and hmac.compare_digest(given.encode(), self.token.encode())

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        from http.cookies import CookieError, SimpleCookie
        from urllib.parse import parse_qs

        if scope.get("path") == LAUNCH_PATH:
            query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            if not self._ok((query.get("token") or [None])[0]):
                await _deny(send, "Wrong or missing launch token.", status=401)
                return
            cookie = (f"{LAUNCH_COOKIE}={self.token}; Path=/; HttpOnly; SameSite=Strict").encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 303,
                    # Always on to the UI's root: never an address from the query.
                    "headers": [(b"location", b"/"), (b"set-cookie", cookie)],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        auth = headers.get("authorization", "")
        if auth[:7].lower() == "bearer " and self._ok(auth[7:].strip()):
            await self.app(scope, receive, send)
            return
        jar: SimpleCookie = SimpleCookie()
        with suppress(CookieError):
            jar.load(headers.get("cookie", ""))
        morsel = jar.get(LAUNCH_COOKIE)
        if self._ok(morsel.value if morsel else None):
            await self.app(scope, receive, send)
            return
        await _deny(send, "This buckclips server needs its launch token.", status=401)


# --- state ----------------------------------------------------------------------------


class ServerState:
    """What the routes share: settings, the project folders and the jobs."""

    def __init__(self, opts: AppOptions) -> None:
        self.opts = opts
        self.config_path = opts.config_path
        settings = self.settings()
        root = opts.workspace_root or settings.paths.workspace_root.expanduser()
        self.workspace_root = root.resolve()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        store = opts.store or SQLiteJobStore(self.workspace_root / ".buckclips" / "jobs.sqlite")
        self.spaces = opts.spaces or (lambda _owner: self.workspace_root)
        self.jobs = JobManager(store, spaces=self.spaces, config_path=opts.config_path)
        if opts.allow_local_paths and self.jobs.on_finished is None:
            # Local server: tell the user when clips are ready (Discord, Telegram, webhook).
            self.jobs.on_finished = self._alert_finished
        self._doctor: tuple[float, list[dict[str, Any]]] | None = None
        self.autopilot: AutopilotScheduler | None = None
        if opts.allow_autopilot:
            watches = WatchStore(self.workspace_root / ".buckclips" / "autopilot.json")
            self.autopilot = AutopilotScheduler(
                watches,
                self.settings,
                self._autopilot_run,
                start_live=self._autopilot_live if opts.allow_live else None,
            )

    def _autopilot_run(self, watch: Watch, video: Video) -> tuple[str | None, str | None]:
        """Queue a run for a new video of a watched channel: (project id, job id)."""
        body = RunRequest(source=video.url, **watch.options)
        try:
            out = queue_run(self, watch.owner, body)
        except HTTPException as exc:
            raise RuntimeError(str(exc.detail)) from exc
        return out.get("project"), out.get("id")

    def _autopilot_live(self, watch: Watch, stream: LiveNow) -> tuple[str | None, str | None]:
        """Start a live session for a watched channel that just went live: (None, job id).

        The session's project is made by the job once recording starts.
        """
        active = self.store.list_jobs(20, None, watch.owner, active_only=True)
        if any(j.kind == "live" for j in active):
            raise RuntimeError("another live session is already recording")
        job = self.jobs.submit("live", LiveRequest(url=stream.url).model_dump(), None, watch.owner)
        return None, job.id

    def _alert_finished(self, job: Job) -> None:
        """Send alerts for a finished run or live session, in the background."""
        from buckclips import alerts

        if job.kind not in ("run", "live") or job.status not in ("done", "failed"):
            return
        if not alerts.enabled_channels():
            return
        alert = job_alert(self, job)
        if alert is None:
            return

        def deliver() -> None:
            for d in alerts.send(alert):
                if not d.ok:
                    log.warning("alert to %s failed: %s", d.channel, d.error)

        threading.Thread(target=deliver, name=f"alert-{job.id}", daemon=True).start()

    @property
    def store(self) -> JobStore:
        return self.jobs.store

    def settings(self) -> Settings:
        return load_settings(self.config_path, user_config=self.opts.user_config)

    def space(self, owner: str) -> Path:
        path = self.spaces(owner)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def project(self, owner: str, project_id: str) -> Workspace:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", project_id):
            raise HTTPException(404, "no such project")
        root = self.space(owner) / project_id
        if not projects.is_project(root):
            raise HTTPException(404, "no such project")
        return Workspace(root)

    def job(self, owner: str, job_id: str) -> Job:
        job = self.store.get(job_id)
        if job is None or job.owner != owner:
            raise HTTPException(404, "no such job")
        return job

    def doctor(self, refresh: bool = False) -> list[dict[str, Any]]:
        if self._doctor and not refresh and time.monotonic() - self._doctor[0] < _DOCTOR_TTL_S:
            return self._doctor[1]
        from buckclips.doctor import run_checks

        checks = [
            {"name": c.name, "status": c.status.value, "detail": c.detail, "fix": c.fix}
            for c in run_checks(self.settings())
        ]
        self._doctor = (time.monotonic(), checks)
        return checks


class UIFiles(StaticFiles):
    """The built UI. Pages are revalidated on every load, so an upgrade shows at once;
    hashed build assets (``/_next/static``) never change and are cached for a year."""

    async def get_response(self, path: str, scope: Scope) -> Any:
        response = await super().get_response(path, scope)
        if path.startswith("_next/static/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


def find_ui_dir() -> Path | None:
    """The built web UI: the packaged copy, or ``web/out`` in a git checkout."""
    import os

    env = os.environ.get("BUCKCLIPS_UI_DIR")
    candidates = [Path(env)] if env else []
    here = Path(__file__).resolve().parent
    candidates += [here / "static", here.parent.parent / "web" / "out"]
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return None


_NO_UI = """<!doctype html><html><head><meta charset="utf-8"><title>buckclips</title>
<style>body{font:16px/1.5 -apple-system,system-ui,sans-serif;max-width:640px;margin:60px auto;
padding:0 20px;color:#222}code{background:#eee;padding:2px 6px;border-radius:4px}</style></head>
<body><h1>buckclips server is running</h1>
<p>The web UI isn't built yet. From the repository:
<code>cd web && pnpm install && pnpm build</code>
(or run <code>buckclips serve --build-ui</code>), then reload.</p>
<p>The API is at <a href="/api/v1/health">/api/v1/health</a>; docs at <a href="/docs">/docs</a>.</p>
</body></html>"""


def create_app(config_path: Path | None = None, **kwargs: Any) -> Any:
    """Build the app (keyword arguments are :class:`AppOptions` fields)."""
    return build_app(AppOptions(config_path=config_path, **kwargs))


def _mcp_server(state: ServerState) -> Any:
    """The MCP server, sharing this server's projects folder and job queue."""
    if not state.opts.allow_local_paths:
        raise ValueError("MCP over HTTP is for the local server (its tools use local paths)")
    from buckclips_server.mcp_server import Clipper, build_mcp

    clipper = Clipper(state.config_path, root=state.workspace_root, jobs=state.jobs)
    return build_mcp(state.config_path, clipper=clipper)


def build_app(opts: AppOptions) -> FastAPI:
    """Build the app from options (the hosted product's entry point).

    Raises:
        ValueError: ``launch_token`` is set but shorter than 16 characters.
    """
    if opts.launch_token is not None and len(opts.launch_token) < 16:
        raise ValueError("the launch token must be at least 16 characters")
    state = ServerState(opts)
    if opts.allow_local_paths:
        # This machine's own keys, saved from Settings (never on a hosted server).
        from buckclips.apikeys import load_into_environ

        load_into_environ()

    mcp_server = _mcp_server(state) if opts.mcp_http else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if opts.start_jobs:
            state.jobs.start()
        if state.autopilot is not None and opts.start_jobs:
            state.autopilot.start()
        async with AsyncExitStack() as stack:
            if mcp_server is not None:
                # The MCP app is mounted below, so its own lifespan never runs: its
                # session manager runs here instead.
                await stack.enter_async_context(mcp_server.session_manager.run())
            yield
        if state.autopilot is not None:
            await asyncio.to_thread(state.autopilot.shutdown)
        if opts.start_jobs:
            await asyncio.to_thread(state.jobs.shutdown)

    app = FastAPI(
        title="buckclips",
        version=buckclips.__version__,
        summary="API of the buckclips AI clipper.",
        lifespan=lifespan,
    )
    app.state.buckclips = state
    for extra in opts.routers:
        app.include_router(extra)
    app.include_router(_router(state))
    if opts.extra_origins:
        # Only origins the operator listed (the UI's dev server, the hosted site);
        # never a wildcard.
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(opts.extra_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["content-type", "last-event-id"],
        )
    if opts.launch_token:
        # Added first, so it runs after the Host/Origin check (the last one added runs
        # first): a rebinding page is refused before the token is even looked at.
        app.add_middleware(LaunchToken, token=opts.launch_token)
    app.add_middleware(
        HostAndOrigin, hosts=opts.hosts or LOCAL_HOSTS, extra_origins=opts.extra_origins
    )
    if mcp_server is not None:
        from mcp.server.transport_security import TransportSecuritySettings

        # HostAndOrigin above already guards /mcp (and knows --allow-host names).
        mcp_app = mcp_server.streamable_http_app(
            streamable_http_path="/mcp",
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        # Before the UI's catch-all mount, so /mcp reaches MCP.
        app.router.routes.extend(mcp_app.routes)

    ui = opts.ui_dir or find_ui_dir()
    if ui is not None:
        app.mount("/", UIFiles(directory=ui, html=True), name="ui")
    else:

        @app.get("/", include_in_schema=False)
        def no_ui() -> HTMLResponse:
            return HTMLResponse(_NO_UI)

    return app


# --- routes -----------------------------------------------------------------------------


def _router(state: ServerState) -> APIRouter:
    r = APIRouter(prefix=API)

    def _agent_setup(request: Request) -> dict[str, Any]:
        import os
        import sys

        if not state.opts.allow_local_paths:
            raise HTTPException(404, "MCP for the hosted edition is set up in your account")
        env = {k: v for k, v in os.environ.items() if k.startswith("BUCKCLIPS_PATHS__")}
        env["BUCKCLIPS_PATHS__WORKSPACE_ROOT"] = str(state.workspace_root)
        base = str(request.base_url).rstrip("/")
        stdio = {"command": sys.executable, "args": ["-m", "buckclips_cli", "mcp"], "env": env}
        return {
            "stdio": stdio,
            "http": {"enabled": state.opts.mcp_http, "url": f"{base}/mcp"},
        }

    # --- health, settings, doctor -------------------------------------------------

    @r.get("/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": buckclips.__version__,
            "edition": "local" if state.opts.allow_local_paths else "hosted",
            "features": {
                "live": state.opts.allow_live,
                "local_paths": state.opts.allow_local_paths,
                "upload": True,
                "autopilot": state.autopilot is not None,
                "accounts": False,
                "mcp_http": state.opts.mcp_http,
                **state.opts.features,
            },
        }

    @r.get("/agents")
    def agents(request: Request, _owner: OwnerDep) -> dict[str, Any]:
        """How an AI agent (Claude Code, Cursor, …) connects to this buckclips over MCP.

        The stdio command is this very Python, so it's right for a checkout and for
        any installed copy alike; it gets the same projects folder and
        tools (ffmpeg) through the environment.
        """
        return _agent_setup(request)

    @r.post("/agents/test")
    async def agents_test(
        body: AgentTestBody, request: Request, _owner: OwnerDep
    ) -> dict[str, Any]:
        """Connect the way an agent would (stdio or HTTP), list the tools, report how it went."""
        from buckclips_server.agent_check import check

        setup = _agent_setup(request)
        if body.transport == "http" and not setup["http"]["enabled"]:
            raise HTTPException(
                409, "MCP over HTTP is off: start the app with `buckclips serve --mcp`"
            )
        token = state.opts.launch_token
        headers = {"authorization": f"Bearer {token}"} if token else {}
        return await check(body.transport, setup["stdio"], setup["http"]["url"], headers=headers)

    @r.get("/settings")
    def settings_view(owner: OwnerDep) -> dict[str, Any]:
        """The settings the UI shows, and whether each model role has a key."""
        from buckclips.actions import detect_presets, preset_weights
        from buckclips.detect.rank import estimate_per_hour
        from buckclips.providers import local as local_ai
        from buckclips.providers.llm import provider_ready

        s = state.settings()
        roles = {}
        for role in ("bulk", "rank", "vision", "package"):
            model = getattr(s.models, role)
            ok, missing = provider_ready(model, s)
            roles[role] = {
                "model": model, "ready": ok, "missing": missing, "local": local_ai.is_local(model)
            }  # fmt: skip
        local = state.opts.allow_local_paths
        from buckclips import apikeys

        return {
            "keys": apikeys.status() if local else None,
            "keychain": apikeys.keychain_available() if local else False,
            "workspace_root": str(state.space(owner)) if local else None,
            "models": roles,
            # Ranking and titles need bulk, rank and package. Frame review (vision) is an
            # extra that is skipped with a note when its model isn't available, so a
            # text-only local setup is ready.
            "llm_ready": all(roles[r]["ready"] for r in ("bulk", "rank", "package")),
            # Worst-case AI cost of an hour of video with these models (local = free).
            "cost_per_hour_usd": estimate_per_hour(s)["total_usd"],
            "local_ai": (
                {"api_base": s.local.api_base, "api_base_kind": s.local.api_base_kind}
                if local
                else None
            ),
            "cost": s.cost.model_dump(mode="json"),
            "rank_enabled": s.detect.rank.enabled,
            "render": {
                "max_height": s.render.max_height,
                "quality": s.render.quality,
                "short_layout": s.render.short_layout,
            },
            "captions": {
                "style": s.captions.style,
                "script": s.captions.script,
                "enabled": s.captions.enabled,
                "safe_zone": s.captions.safe_zone,
                "short_position": s.captions.short_position,
            },
            # Covered edges of a 9:16 frame per app, as fractions (ADR 0033), for the
            # editor's phone-frame overlay.
            "safe_zones": {name: asdict(zone) for name, zone in SAFE_ZONES.items()},
            "transcribe": {"backend": s.transcribe.backend, "language": s.transcribe.language},
            "presets": detect_presets(),
            # What each stream type listens for, with the user's own weight overrides.
            "preset_weights": {
                name: {**weights, **s.detect.weights} for name, weights in preset_weights().items()
            },
            "detect": {
                "preset": s.detect.preset,
                "short_min_s": s.detect.short.min_s,
                "short_max_s": s.detect.short.max_s,
            },
            "live": {
                "manual_clip_s": s.live.manual_clip_s,
                "rtmp_port": s.live.rtmp_port,
                "clip_while_live": s.live.clip_while_live,
            },
            "keys_help": "Add a key to .env in the folder you run buckclips from "
            "(see .env.example), then restart the server.",
        }

    @r.put("/settings/keys/{provider_id}")
    def save_key(provider_id: str, body: KeyBody, _owner: OwnerDep) -> dict[str, Any]:
        """Save a provider key to this machine's keychain (local server only)."""
        from buckclips import apikeys

        _local_only()
        try:
            apikeys.save(provider_id, body.value)
        except KeyError as exc:
            raise HTTPException(404, "unknown provider") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except apikeys.KeyStoreUnavailableError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"keys": apikeys.status()}

    @r.delete("/settings/keys/{provider_id}")
    def delete_key(provider_id: str, _owner: OwnerDep) -> dict[str, Any]:
        from buckclips import apikeys

        _local_only()
        try:
            apikeys.remove(provider_id)
        except KeyError as exc:
            raise HTTPException(404, "unknown provider") from exc
        except apikeys.KeyStoreUnavailableError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"keys": apikeys.status()}

    # --- alerts ------------------------------------------------------------------------

    def _alerts_view() -> dict[str, Any]:
        from buckclips import alerts, apikeys

        out = []
        for channel, names in alerts.CHANNEL_VARS.items():
            values = alerts.channel_values(channel)
            out.append({
                "id": channel,
                "name": alerts.CHANNEL_NAMES[channel],
                "set": alerts.configured(channel),
                "fields": [
                    {"env": n, "required": req, "set": bool(values[n]),
                     "source": apikeys.source_of(n),
                     # Only the chat ID is shown back; the rest are secrets.
                     "value": values[n] if n.endswith("_CHAT_ID") else None,
                     "hint": values[n][-4:] if values[n] and not n.endswith("_CHAT_ID")
                     and len(values[n]) >= 12 else None}
                    for n, req in names
                ],
            })  # fmt: skip
        return {"channels": out, "keychain": apikeys.keychain_available()}

    @r.get("/settings/alerts")
    def alerts_view(_owner: OwnerDep) -> dict[str, Any]:
        _local_only()
        return _alerts_view()

    @r.put("/settings/alerts/{channel}")
    def save_alert(channel: str, body: AlertBody, _owner: OwnerDep) -> dict[str, Any]:
        """Save one channel's settings to this machine's keychain (local server only)."""
        from buckclips import alerts, apikeys

        _local_only()
        if channel not in alerts.CHANNEL_VARS:
            raise HTTPException(404, "unknown alert channel")
        ch: alerts.Channel = channel
        names = {n for n, _ in alerts.CHANNEL_VARS[ch]}
        if set(body.values) - names:
            raise HTTPException(422, f"unknown fields for {channel}")
        merged = {**alerts.channel_values(ch), **{k: v.strip() for k, v in body.values.items()}}
        problem = alerts.validate(ch, merged)
        if problem:
            raise HTTPException(422, problem)
        try:
            for name, value in body.values.items():
                if value.strip():
                    apikeys.save_secret(name, value)
                else:
                    apikeys.remove_secret(name)
        except apikeys.KeyStoreUnavailableError as exc:
            raise HTTPException(409, str(exc)) from exc
        return _alerts_view()

    @r.delete("/settings/alerts/{channel}")
    def delete_alert(channel: str, _owner: OwnerDep) -> dict[str, Any]:
        from buckclips import alerts, apikeys

        _local_only()
        if channel not in alerts.CHANNEL_VARS:
            raise HTTPException(404, "unknown alert channel")
        try:
            for name, _ in alerts.CHANNEL_VARS[channel]:
                apikeys.remove_secret(name)
        except apikeys.KeyStoreUnavailableError as exc:
            raise HTTPException(409, str(exc)) from exc
        return _alerts_view()

    @r.post("/settings/alerts/{channel}/test")
    async def test_alert(channel: str, _owner: OwnerDep) -> dict[str, Any]:
        """Send a sample alert to one channel and say whether it arrived."""
        from buckclips import alerts

        _local_only()
        if channel not in alerts.CHANNEL_VARS:
            raise HTTPException(404, "unknown alert channel")
        ch: alerts.Channel = channel
        if not alerts.configured(ch):
            raise HTTPException(422, f"Set up {alerts.CHANNEL_NAMES[ch]} first.")
        sample = alerts.test_alert(state.opts.app_url)
        (result,) = await asyncio.to_thread(alerts.send, sample, [ch])
        return {"ok": result.ok, "error": result.error}

    @r.put("/settings/captions")
    def save_captions(body: CaptionsBody, _owner: OwnerDep) -> dict[str, Any]:
        """Change caption settings (the safe zone); saved in the user config file."""
        _local_only()
        write_user_models(state.opts.user_config, {"safe_zone": body.safe_zone}, "captions")
        return {"captions": {"safe_zone": body.safe_zone}}

    @r.put("/settings/models")
    def save_models(body: ModelsBody, _owner: OwnerDep) -> dict[str, Any]:
        """Pick the model for each AI role; saved in the user config file."""
        from buckclips import apikeys

        _local_only()
        models: dict[str, str] = {}
        if body.preset:
            try:
                preset = apikeys.provider(body.preset).preset
            except KeyError as exc:
                raise HTTPException(404, "unknown provider") from exc
            if preset is None:
                raise HTTPException(422, "pick a model for each role for this provider")
            models.update(preset)
        for role in ("bulk", "rank", "vision", "package"):
            value = getattr(body, role)
            if value:
                models[role] = value.strip()
        if not models and body.api_base is None:
            raise HTTPException(422, "nothing to change")
        if models:
            write_user_models(state.opts.user_config, models)
        if body.api_base is not None:
            saved = {"api_base": body.api_base.strip(), "api_base_kind": body.api_base_kind or ""}
            write_user_models(state.opts.user_config, saved, "local")
        return {"models": models}

    # A POST, not a GET: it makes this server call the address it is given, and only
    # non-GET requests are refused from other origins (a web page could otherwise aim it).
    @r.post("/settings/local-models")
    def local_models(body: LocalModelsBody, _owner: OwnerDep) -> dict[str, Any]:
        """The models a local server (Ollama, LM Studio, …) has, for picking one."""
        from buckclips.providers import local as local_ai

        _local_only()
        kind = body.kind
        base = body.api_base.strip().rstrip("/") or local_ai.base_url(kind, state.settings())
        if not re.match(r"^https?://", base):
            raise HTTPException(422, "the address must start with http:// or https://")
        try:
            found = local_ai.list_models(kind, base)
        except (OSError, ValueError):
            return {"base": base, "running": False, "models": [],
                    "problem": f"Nothing is answering at {base}."}  # fmt: skip
        return {"base": base, "running": True, "problem": None,
                "models": [m.__dict__ for m in found]}  # fmt: skip

    @r.post("/settings/local-test")
    def local_test(body: LocalTestBody, _owner: OwnerDep) -> dict[str, Any]:
        """Ask a local model for a tiny JSON reply: does it answer, and how fast."""
        import litellm

        from buckclips.providers import local as local_ai
        from buckclips.providers.llm import extract_json
        from buckclips.redact import redact

        _local_only()
        if not local_ai.is_local(body.model):
            raise HTTPException(422, "not a local model (ollama_chat/, lm_studio/, hosted_vllm/)")
        s = state.settings()
        if body.api_base:
            s = s.model_copy(
                update={
                    "local": s.local.model_copy(
                        update={
                            "api_base": body.api_base,
                            "api_base_kind": local_ai.kind_of(body.model) or "",
                        }
                    )
                }
            )
        opts = {**local_ai.call_options(body.model, s), "timeout": 300}
        t0 = time.monotonic()
        try:
            resp = litellm.completion(
                model=body.model,
                messages=[{"role": "system", "content": _PING_PROMPT},
                          {"role": "user", "content": "Are you there?"}],
                max_tokens=40, drop_params=True, **opts,
            )  # fmt: skip
            text = resp.choices[0].message.content or ""
            seconds = round(time.monotonic() - t0, 1)
            try:
                extract_json(text)
                json_ok = True
            except ValueError:
                json_ok = False
        except Exception as exc:
            return {"ok": False, "seconds": round(time.monotonic() - t0, 1),
                    "error": redact(str(exc))[:400]}  # fmt: skip
        return {"ok": True, "seconds": seconds, "json": json_ok,
                "note": None if json_ok else "It answered, but not with clean JSON: a "
                "bigger model will pick clips more reliably."}  # fmt: skip

    def _local_only() -> None:
        if not state.opts.allow_local_paths:
            raise HTTPException(404, "not available")

    @r.get("/doctor")
    def doctor(_owner: OwnerDep, refresh: bool = False) -> dict[str, Any]:
        if not state.opts.allow_local_paths:
            raise HTTPException(404, "not available")
        checks = state.doctor(refresh)
        return {"checks": checks, "ok": not any(c["status"] == "fail" for c in checks)}

    # --- projects -------------------------------------------------------------------

    @r.get("/projects")
    def list_projects(owner: OwnerDep) -> dict[str, Any]:
        return {"projects": projects.list_projects(state.space(owner))}

    @r.get("/projects/{project_id}")
    def get_project(project_id: str, owner: OwnerDep) -> dict[str, Any]:
        jobs = state.store.list_jobs(10, project_id, owner)
        try:
            data = projects.detail(state.project(owner, project_id))
        except HTTPException:
            data = None
        if data is None:
            # A run that was just started has no folder until its first step
            # writes one: show it as starting instead of "no such project".
            if not jobs:
                raise HTTPException(404, "no such project")
            data = projects.pending(project_id, jobs[0])
        if not state.opts.allow_local_paths:
            data["source"] = _public_source(data.get("source"))
        data["jobs"] = [j.public() for j in jobs]
        return data

    @r.delete("/projects/{project_id}")
    def delete_project(project_id: str, owner: OwnerDep) -> dict[str, Any]:
        """Delete a project folder and everything in it (videos, plans, media)."""
        import shutil

        ws = state.project(owner, project_id)
        if state.store.list_jobs(5, project_id, owner, active_only=True):
            raise HTTPException(409, "a job is working on this project; cancel it first")
        shutil.rmtree(ws.root)
        return {"deleted": project_id}

    @r.get("/projects/{project_id}/files/{path:path}")
    def get_file(project_id: str, path: str, owner: OwnerDep) -> FileResponse:
        ws = state.project(owner, project_id)
        try:
            target = ws.path(path).resolve()
        except ValueError as exc:
            raise HTTPException(404, "not found") from exc
        if not target.is_file() or not target.is_relative_to(ws.root):
            raise HTTPException(404, "not found")
        if target.name.startswith(".") or target.suffix in (".sqlite", ".env"):
            raise HTTPException(404, "not found")
        return FileResponse(target, headers={"Cache-Control": "no-cache"})

    @r.get("/projects/{project_id}/plans/{clip_id}")
    def get_plan(project_id: str, clip_id: str, owner: OwnerDep, sub: str = "") -> dict[str, Any]:
        ws = _sub(state.project(owner, project_id), sub)
        path = _plan_path(ws, clip_id)
        return dict(json.loads(path.read_text()))

    @r.get("/projects/{project_id}/transcript")
    def transcript_window(
        project_id: str,
        owner: OwnerDep,
        start: float = Query(0, ge=0),
        end: float = Query(..., gt=0),
        sub: str = "",
    ) -> dict[str, Any]:
        """Words spoken between ``start`` and ``end`` (source seconds), for trimming."""
        from buckclips.models import Transcript
        from buckclips.pipeline import read_model

        if end - start > 1800:
            raise HTTPException(422, "ask for at most 30 minutes at a time")
        ws = _sub(state.project(owner, project_id), sub)
        path = ws.path("transcript.json")
        if not path.exists():
            return {"words": [], "language": None}
        t = read_model(path, Transcript)
        words = [
            {"start": w.start, "end": w.end, "text": w.text}
            for seg in t.segments
            if seg.end > start and seg.start < end
            for w in seg.words
            if w.end > start and w.start < end
        ]
        return {"words": words, "language": t.language}

    @r.put("/projects/{project_id}/plans/{clip_id}")
    def edit_plan(
        project_id: str, clip_id: str, edit: PlanEdit, owner: OwnerDep, sub: str = ""
    ) -> dict[str, Any]:
        """Change a clip's times, text or layout. Re-render to see it (POST .../render)."""
        ws = _sub(state.project(owner, project_id), sub)
        return apply_edit(_plan_path(ws, clip_id), edit, state.settings())

    @r.put("/projects/{project_id}/captions")
    def captions_for_all(
        project_id: str, body: CaptionsForAll, owner: OwnerDep, sub: str = ""
    ) -> dict[str, Any]:
        """Give every clip the same caption style and look. Re-render to see it."""
        from buckclips.models import PlanIndex
        from buckclips.pipeline import read_model

        ws = _sub(state.project(owner, project_id), sub)
        index_path = ws.path("plans/index.json")
        if not index_path.exists():
            raise HTTPException(409, "this project has no edit plans yet; run it first")
        edit = PlanEdit(caption_style=body.caption_style, caption_look=body.caption_look)
        changed = 0
        for entry in read_model(index_path, PlanIndex).plans:
            path = ws.path(entry.path)
            if path.exists():
                apply_edit(path, edit)
                changed += 1
        return {"changed": changed}

    @r.post("/projects/{project_id}/render", status_code=202)
    def render(
        project_id: str, body: RenderRequest, owner: OwnerDep, sub: str = ""
    ) -> dict[str, Any]:
        ws = _sub(state.project(owner, project_id), sub)
        busy = _busy(state, owner, project_id)
        if busy is not None:
            return busy
        if not ws.path("plans/index.json").exists():
            raise HTTPException(409, "this project has no edit plans yet; run it first")
        target = ws.root.relative_to(state.space(owner)).as_posix()
        return state.jobs.submit("render", body.model_dump(), target, owner).public()

    @r.post("/projects/{project_id}/best-of", status_code=202)
    def best_of(project_id: str, owner: OwnerDep) -> dict[str, Any]:
        ws = state.project(owner, project_id)
        if not projects.is_live(ws):
            raise HTTPException(409, "best-of is for live sessions")
        busy = _busy(state, owner, project_id, ("best_of",))
        if busy is not None:
            return busy
        return state.jobs.submit("best_of", {}, project_id, owner).public()

    @r.post("/projects/{project_id}/clip", status_code=202)
    def clip(project_id: str, body: ClipRequest, owner: OwnerDep) -> dict[str, Any]:
        """'Clip that!' on a live session, running here, elsewhere or finished."""
        from buckclips.actions import live_session_running, request_live_clip

        ws = state.project(owner, project_id)
        if not projects.is_live(ws):
            raise HTTPException(409, "clipping the last seconds is for live sessions")
        seconds = body.seconds or state.settings().live.manual_clip_s
        job = state.jobs.running_for(project_id, "live", owner)
        if job is not None:
            state.jobs.send(job.id, {"cmd": "clip", "seconds": seconds})
            return {"requested": True, "seconds": seconds, "job": job.public()}
        if live_session_running(ws):  # a `buckclips live` in a terminal
            request_live_clip(ws, seconds)
            return {"requested": True, "seconds": seconds, "job": None}
        made = state.jobs.submit("clip", {"seconds": seconds}, project_id, owner)
        return {"requested": False, "seconds": seconds, "job": made.public()}

    @r.post("/projects/{project_id}/stop", status_code=202)
    def stop(project_id: str, body: StopRequest, owner: OwnerDep) -> dict[str, Any]:
        """End a live session started from this server (it reviews the last stretch)."""
        job = state.jobs.running_for(project_id, "live", owner)
        if job is None:
            raise HTTPException(409, "no live session from this server is running here")
        state.jobs.send(job.id, {"cmd": "stop", "skip_review": body.skip_review})
        return job.public()

    # --- uploads ----------------------------------------------------------------------

    @r.put("/uploads/{filename}", status_code=201)
    async def upload(filename: str, request: Request, owner: OwnerDep) -> dict[str, Any]:
        """Upload a video (the request body is the file). Returns an id to run."""
        name = re.sub(r"[^A-Za-z0-9._ -]+", "", Path(filename).name).strip() or "video.mp4"
        if Path(name).suffix.lower() not in VIDEO_SUFFIXES:
            raise HTTPException(415, "upload a video file (mp4, mkv, mov, webm, …)")
        length = request.headers.get("content-length")
        limit = state.opts.max_upload_bytes
        if length and length.isdigit() and int(length) > limit:
            raise HTTPException(413, f"the file is larger than {limit / 1024**3:.0f} GB")
        # One folder per upload keeps the file's own name, which becomes the title.
        upload_id = uuid.uuid4().hex[:12]
        folder = state.space(owner) / UPLOADS / upload_id
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        partial = folder / f".{name}.part"
        size = 0
        try:
            with partial.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, "the file is too large")
                    await asyncio.to_thread(f.write, chunk)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        if size == 0:
            partial.unlink(missing_ok=True)
            raise HTTPException(400, "the upload was empty")
        partial.rename(target)
        return {"id": f"upload:{upload_id}", "name": name, "bytes": size}

    # --- jobs -------------------------------------------------------------------------

    @r.post("/runs", status_code=202)
    def start_run(body: RunRequest, owner: OwnerDep) -> dict[str, Any]:
        return queue_run(state, owner, body)

    # --- autopilot ----------------------------------------------------------------------

    def _pilot() -> AutopilotScheduler:
        if state.autopilot is None:
            raise HTTPException(403, "Autopilot isn't available here.")
        return state.autopilot

    def _watch(owner: str, watch_id: str) -> Watch:
        watch = _pilot().store.get(owner, watch_id)
        if watch is None:
            raise HTTPException(404, "no such watch")
        return watch

    def _check_live_ok(url: str) -> None:
        if not _pilot().live_enabled:
            raise HTTPException(403, "Live sessions aren't available here.")
        if live_url(url) is None:
            raise HTTPException(
                422, "Only YouTube and Twitch channels can start live sessions by themselves."
            )

    def _check_options(options: WatchOptions) -> dict[str, Any]:
        if options.preset is not None:
            from buckclips.actions import detect_presets

            if options.preset not in detect_presets():
                raise HTTPException(422, f"unknown preset; choose from {detect_presets()}")
        return options.model_dump(exclude_none=True)

    @r.get("/autopilot")
    def list_watches(owner: OwnerDep) -> dict[str, Any]:
        return {"watches": [w.public() for w in _pilot().store.list(owner)]}

    @r.post("/autopilot", status_code=201)
    async def add_watch(body: WatchCreate, owner: OwnerDep) -> dict[str, Any]:
        pilot = _pilot()
        url = body.url.strip()
        try:
            feeds = feed_urls(url)
        except IngestError as exc:
            raise HTTPException(422, str(exc)) from exc
        if state.opts.check_url is not None:
            state.opts.check_url(url)
        for existing in pilot.store.list(owner):
            if feed_urls(existing.url) == feeds:
                raise HTTPException(409, "You're already watching this channel.")
        if body.live:
            _check_live_ok(url)
        watch = Watch(
            id=new_watch_id(),
            owner=owner,
            url=url,
            options=_check_options(body.options),
            every_min=body.every_min,
            backfill=body.backfill,
            live=body.live,
            created_at=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        )
        pilot.store.add(watch)
        # First check now: finds the channel's name and remembers what's already there.
        checked = await asyncio.to_thread(pilot.check_now, owner, watch.id)
        return (checked or watch).public()

    @r.put("/autopilot/{watch_id}")
    def update_watch(watch_id: str, body: WatchUpdate, owner: OwnerDep) -> dict[str, Any]:
        current = _watch(owner, watch_id)
        options = _check_options(body.options) if body.options is not None else None
        if body.live:
            _check_live_ok(current.url)

        def change(w: Watch) -> None:
            if body.enabled is not None:
                w.enabled = body.enabled
            if body.every_min is not None:
                w.every_min = body.every_min
            if options is not None:
                w.options = options
            if body.live is not None:
                w.live = body.live
                w.live_error = None

        updated = _pilot().store.update(owner, watch_id, change)
        if updated is None:
            raise HTTPException(404, "no such watch")
        return updated.public()

    @r.delete("/autopilot/{watch_id}")
    def delete_watch(watch_id: str, owner: OwnerDep) -> dict[str, Any]:
        if not _pilot().store.remove(owner, watch_id):
            raise HTTPException(404, "no such watch")
        return {"deleted": watch_id}

    @r.post("/autopilot/{watch_id}/check")
    async def check_watch(watch_id: str, owner: OwnerDep) -> dict[str, Any]:
        _watch(owner, watch_id)
        checked = await asyncio.to_thread(_pilot().check_now, owner, watch_id)
        if checked is None:
            raise HTTPException(404, "no such watch")
        return checked.public()

    @r.post("/live", status_code=202)
    def start_live(body: LiveRequest, owner: OwnerDep) -> dict[str, Any]:
        if not state.opts.allow_live:
            raise HTTPException(403, "live sessions aren't available here yet")
        if (body.url is None or not body.url.strip()) == (not body.obs):
            raise HTTPException(422, "Give a live URL, or choose OBS (not both).")
        if any(j.kind == "live" for j in state.store.list_jobs(20, None, owner, active_only=True)):
            raise HTTPException(409, "A live session is already running; stop it first.")
        if body.facecam and body.facecam.strip().lower() not in ("none", "auto"):
            from buckclips.layout.stage import parse_facecam_arg

            try:
                parse_facecam_arg(body.facecam)  # fractions only: the size isn't known yet
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return state.jobs.submit("live", body.model_dump(), None, owner).public()

    @r.get("/jobs")
    def list_jobs(
        owner: OwnerDep, limit: int = Query(30, ge=1, le=200), project: str | None = None
    ) -> dict[str, Any]:
        return {"jobs": [j.public() for j in state.store.list_jobs(limit, project, owner)]}

    @r.get("/jobs/{job_id}")
    def get_job(job_id: str, owner: OwnerDep) -> dict[str, Any]:
        return state.job(owner, job_id).public()

    @r.post("/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, owner: OwnerDep) -> dict[str, Any]:
        job = state.job(owner, job_id)
        if job.kind == "live" and job.status == "running":
            # Cancelling a live session = stop now and skip the final review.
            state.jobs.send(job_id, {"cmd": "stop", "skip_review": True})
        else:
            state.jobs.cancel(job_id)
        return state.job(owner, job_id).public()

    @r.get("/jobs/{job_id}/events")
    async def job_events(
        job_id: str, request: Request, owner: OwnerDep, after: int = 0
    ) -> StreamingResponse:
        """Server-sent events for one job until it ends (``Last-Event-ID`` resumes)."""
        state.job(owner, job_id)
        last = request.headers.get("last-event-id")
        seq = int(last) if last and last.isdigit() else after

        async def stream() -> AsyncIterator[str]:
            nonlocal seq
            yield "retry: 2000\n\n"
            idle = 0.0
            while True:
                if await request.is_disconnected():
                    return
                events = await asyncio.to_thread(state.store.events_since, job_id, seq)
                for s, ev in events:
                    seq = s
                    kind = ev.get("type", "message")
                    yield f"id: {s}\nevent: {kind}\ndata: {json.dumps(ev)}\n\n"
                job = await asyncio.to_thread(state.store.get, job_id)
                if job is not None and job.status in FINAL and not events:
                    yield f"event: end\ndata: {json.dumps(job.public())}\n\n"
                    return
                idle = 0.0 if events else idle + _SSE_POLL_S
                if idle >= 15:
                    idle = 0.0
                    yield ": keep-alive\n\n"
                await asyncio.sleep(_SSE_POLL_S)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @r.get("/events")
    async def all_events(request: Request, owner: OwnerDep) -> StreamingResponse:
        """Server-sent ``jobs`` snapshots whenever any of your jobs changes."""

        async def stream() -> AsyncIterator[str]:
            seen = -1
            yield "retry: 2000\n\n"
            quiet = 0.0
            while True:
                if await request.is_disconnected():
                    return
                changed = await asyncio.to_thread(state.store.last_event, owner)
                if changed != seen:
                    seen = changed
                    jobs = await asyncio.to_thread(state.store.list_jobs, 30, None, owner)
                    data = json.dumps({"jobs": [j.public() for j in jobs]})
                    yield f"event: jobs\ndata: {data}\n\n"
                    quiet = 0.0
                else:
                    quiet += _SSE_POLL_S * 2
                    if quiet >= 15:
                        quiet = 0.0
                        yield ": keep-alive\n\n"
                await asyncio.sleep(_SSE_POLL_S * 2)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return r


# --- helpers ------------------------------------------------------------------------------


def job_alert(state: ServerState, job: Job) -> Any:
    """The alert for a finished run or live session (``buckclips.alerts.Alert``), or None."""
    from buckclips.alerts import Alert, ClipLine
    from buckclips.alerts import Event as AlertEvent

    base = (state.opts.app_url or "").rstrip("/")
    title, clips, count = "your video", [], 0
    ws = None
    if job.project:
        try:
            ws = state.project(job.owner, job.project)
        except HTTPException:
            ws = None
    if ws is not None:
        card = projects.summary(ws) or {}
        title = str(card.get("title") or title)
        count = int(card.get("clip_count") or 0)
        if card.get("kind") != "live":
            ranked = sorted(projects.vod_clips(ws), key=lambda c: -(c.get("score") or 0))
            clips = [ClipLine(str(c.get("title") or c.get("id")), c.get("score"))
                     for c in ranked[:3]]  # fmt: skip
    elif job.kind == "run":
        title = str(_public_source(job.params.get("source")) or title)
    url = f"{base}/project/?id={job.project}" if base and job.project else (base or None)
    if job.status == "failed":
        return Alert("run_failed", title, job.project, url=url,
                     error=job.error, hint=job.hint)  # fmt: skip
    if count == 0 and job.kind == "run":
        return None  # nothing to post about (e.g. a run stopped at an early stage)
    event: AlertEvent = "live_ended" if job.kind == "live" else "clips_ready"
    return Alert(event, title, job.project, count, clips, url)


def queue_run(state: ServerState, owner: str, body: RunRequest) -> dict[str, Any]:
    """Validate a run request and queue it, or return the project's unfinished job.

    ``POST /runs`` and Autopilot both go through here, so they apply the same checks.
    """
    from buckclips.project import project_id_for

    params = body.model_dump()  # only the declared fields: no settings_overrides
    source = _resolve_source(state, owner, body.source.strip())
    params["source"] = source
    if body.chat_file:
        if not state.opts.allow_local_paths:
            raise HTTPException(422, "chat files can't be read from paths here")
        if not Path(body.chat_file).expanduser().is_file():
            raise HTTPException(422, f"chat file not found: {body.chat_file}")
    if body.facecam and body.facecam.strip().lower() not in ("none", "auto"):
        from buckclips.layout.stage import parse_facecam_arg

        try:
            parse_facecam_arg(body.facecam)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if body.preset is not None:
        from buckclips.actions import detect_presets

        if body.preset not in detect_presets():
            raise HTTPException(422, f"unknown preset; choose from {detect_presets()}")
    if body.until is not None:
        from buckclips.pipeline.stages import stages_until

        try:
            stages_until(body.until)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    from buckclips.actions import clip_part

    try:
        part = clip_part(body.from_time, body.to_time)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    pid = project_id_for(source, part)
    busy = _busy(state, owner, pid)
    if busy is not None:
        return busy
    if state.opts.mutate_run is not None:
        state.opts.mutate_run(owner, params)
    return state.jobs.submit("run", params, pid, owner).public()


def _resolve_source(state: ServerState, owner: str, source: str) -> str:
    """A URL, an upload of this owner (``upload:<id>``), or a local path when allowed."""
    from buckclips.ingest import is_local_source

    if source.startswith("upload:"):
        upload_id = source.removeprefix("upload:")
        if not re.fullmatch(r"[0-9a-f]{12}", upload_id):
            raise HTTPException(422, "unknown upload")
        folder = state.space(owner) / UPLOADS / upload_id
        files = (
            [f for f in folder.iterdir() if not f.name.startswith(".")] if folder.is_dir() else []
        )
        if len(files) != 1 or not files[0].is_file():
            raise HTTPException(422, "that upload is gone; upload the file again")
        return str(files[0])
    if "://" in source:
        if not source.lower().startswith(("http://", "https://")):
            raise HTTPException(422, "Paste an http(s) link.")
        if state.opts.check_url is not None:
            state.opts.check_url(source)
        return source
    if state.opts.allow_local_paths and is_local_source(source):
        return source
    if state.opts.allow_local_paths:
        raise HTTPException(
            422, "Paste a video link (https://…) or the path of a video file on this computer."
        )
    raise HTTPException(422, "Paste a video link (https://…) or upload a file.")


def _public_source(source: str | None) -> str | None:
    """Hide server paths of uploads from hosted users (``upload:<id>`` instead)."""
    if source and "://" not in source:
        return "upload:" + Path(source).parent.name
    return source


def apply_edit(path: Path, edit: PlanEdit, settings: Settings | None = None) -> dict[str, Any]:
    """Apply an edit to the plan file at ``path`` and save it (raises HTTPException 422)."""
    from buckclips.models import TimeRange
    from buckclips.pipeline import read_model, write_model

    plan = read_model(path, EditPlan)
    data = plan.model_dump(mode="json")
    if edit.start is not None or edit.end is not None:
        span = plan.span
        start = span.start if edit.start is None else edit.start
        end = span.end if edit.end is None else edit.end
        if end - start < 1:
            raise HTTPException(422, "a clip must be at least 1 second long")
        # One continuous range: trimming replaces any jump cuts.
        data["segments"] = [TimeRange(start=start, end=end).model_dump()]
        captions = _captions_for_span(path, plan, start, end)
        data["captions"] = None if captions is None else captions.model_dump(mode="json")
    meta = data.setdefault("metadata", {})
    if edit.title is not None:
        meta["title"] = edit.title.strip() or None
    if edit.caption is not None:
        meta["caption"] = edit.caption.strip() or None
    if edit.hashtags is not None:
        tags = [t.strip().lstrip("#") for t in edit.hashtags]
        meta["hashtags"] = [t for t in tags if t]
    if edit.hook is not None:
        data["hook"] = edit.hook.strip() or None
    if edit.caption_style is not None and data.get("captions"):
        data["captions"]["style"] = edit.caption_style
    if edit.caption_look is not None and data.get("captions"):
        look = edit.caption_look
        data["captions"]["look"] = None if look.is_empty() else look.model_dump(exclude_none=True)
    # A split needs its two people found in the video, like a new speaker track.
    want_split = edit.layout == "split"
    if edit.layout is not None and edit.layout != plan.layout.kind and not want_split:
        data["layout"] = _switch_layout(path, data, edit.layout)
    if edit.cam_position is not None or edit.cam_shape is not None:
        from buckclips.render.plan import cam_options

        layout = data["layout"]
        layout.update(cam_options(layout["kind"],
                                  edit.cam_position or layout.get("cam_position", "top"),
                                  edit.cam_shape or layout.get("cam_shape", "rect")))  # fmt: skip
    try:
        new = EditPlan.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(422, f"invalid plan: {exc.errors()[:3]}") from exc
    follow = "split" if want_split else edit.crop_follow
    if follow is not None and (want_split or new.layout.kind not in ("fit", "blur", "split")):
        from buckclips.render.plan import retrack

        try:
            layout = retrack(path.parent.parent, settings or load_settings(), new,
                             follow)  # fmt: skip
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        new = new.model_copy(update={"layout": layout})
    write_model(path, new)
    return dict(new.model_dump(mode="json"))


def _captions_for_span(
    plan_path: Path, plan: EditPlan, start: float, end: float
) -> CaptionPlan | None:
    """The plan's captions for a new ``start``–``end``, words from the transcript.

    A clip moved past its old span needs the transcript's words for the new part.
    Words the plan already has (same timing) are kept as they are, with any text
    you edited and their ``display`` entry; new words get ``display`` the way the
    plan stage writes it (romanized by the built-in rules when the plan has
    romanized text). Without a transcript, only the plan's own words in the span
    are kept.
    """
    from buckclips.models import TimeRange, Transcript
    from buckclips.pipeline import read_model
    from buckclips.render.plan import words_in
    from buckclips.render.romanize import romanize_words

    old = plan.captions
    tpath = plan_path.parent.parent / "transcript.json"
    transcript = read_model(tpath, Transcript) if tpath.exists() else None
    if transcript is None:
        if old is None:
            return None
        kept = [i for i, w in enumerate(old.words) if w.end > start and w.start < end]
        shown = None if old.display is None else [old.display[i] for i in kept]
        return old.model_copy(update={"words": [old.words[i] for i in kept], "display": shown})

    words = words_in(transcript, TimeRange(start=start, end=end))
    if not words:
        return None if old is None else old.model_copy(update={"words": [], "display": None})
    if old is None:
        return CaptionPlan(words=words)

    def key(w: Word) -> tuple[float, float]:
        return round(w.start, 3), round(w.end, 3)

    have = {key(w): i for i, w in enumerate(old.words)}
    out: list[Word] = []
    display: list[str] | None = None if old.display is None else []
    added = False
    for w in words:
        i = have.get(key(w))
        if i is not None:
            out.append(old.words[i])
            if display is not None and old.display is not None:
                display.append(old.display[i])
        else:
            out.append(w)
            added = True
            if display is not None:
                display += romanize_words([w])
    source = old.display_source
    if added and display is not None and source == "llm":
        source = "mixed"
    return old.model_copy(update={"words": out, "display": display, "display_source": source})


def _switch_layout(plan_path: Path, data: dict[str, Any], kind: str) -> dict[str, Any]:
    """Change a plan's layout, filling in what the new one needs.

    A crop needs a track (a centred one when the plan had none); stacked and inset
    need the facecam the project found.
    """
    from buckclips.models import FacecamInfo
    from buckclips.pipeline import read_model

    layout = dict(data["layout"])
    layout["kind"] = kind
    if kind != "fit" and not layout.get("crop_track"):
        start = min(seg["start"] for seg in data["segments"])
        layout["crop_track"] = [{"t": start, "x": 0.5}]
        layout["tracking"] = "center"
    if kind in ("stacked", "inset") and not layout.get("facecam"):
        cam_path = plan_path.parent.parent / "facecam.json"
        cam = read_model(cam_path, FacecamInfo) if cam_path.exists() else None
        if cam is None or not cam.found or cam.box is None:
            raise HTTPException(
                422, "No facecam was found in this video, so this layout isn't available."
            )
        layout["facecam"] = cam.box.model_dump()
    from buckclips.render.plan import cam_options

    layout.update(cam_options(kind, layout.get("cam_position", "top"),
                              layout.get("cam_shape", "rect")))  # fmt: skip
    return layout


def _sub(ws: Workspace, sub: str) -> Workspace:
    """A project inside a project (live clips, the best-of), by relative folder."""
    if not sub:
        return ws
    try:
        root = ws.path(sub)
    except ValueError as exc:
        raise HTTPException(404, "no such project") from exc
    if not projects.is_project(root):
        raise HTTPException(404, "no such project")
    return Workspace(root)


def _plan_path(ws: Workspace, clip_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", clip_id):
        raise HTTPException(404, "no such clip")
    path = ws.path(f"plans/{clip_id}.json")
    if not path.is_file():
        raise HTTPException(404, "no such clip")
    return path


def _busy(
    state: ServerState, owner: str, project_id: str, kinds: tuple[str, ...] | None = None
) -> dict[str, Any] | None:
    """An unfinished job for this project, returned instead of queueing a second one."""
    for job in state.store.list_jobs(20, project_id, owner, active_only=True):
        if kinds is None or job.kind in kinds:
            out = job.public()
            out["existing"] = True
            return out
    return None
