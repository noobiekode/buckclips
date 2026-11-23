"""Typer application: the `buckclips` command."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

import buckclips
from buckclips.config import Settings, load_settings
from buckclips.detect import estimate_cost
from buckclips.doctor import CheckStatus, run_checks
from buckclips.ingest import INGEST_STAGES, IngestError
from buckclips.models import StageRecord
from buckclips.pipeline import PipelineError, Stage, Workspace, run_pipeline
from buckclips.pipeline.stages import stages_until
from buckclips.project import open_project, write_run_summary
from buckclips.providers import CostMeter
from buckclips.redact import install_log_redaction, redact
from buckclips_cli.progress import StageProgress

app = typer.Typer(
    name="buckclips",
    help="AI clipper for gaming streams and VODs. Only clip content you have the rights to.",
    no_args_is_help=True,
    add_completion=False,
)
config_app = typer.Typer(help="Inspect configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")

console = Console()
err_console = Console(stderr=True)

_STATUS_STYLE = {
    CheckStatus.OK: "[green]ok[/]",
    CheckStatus.WARN: "[yellow]warn[/]",
    CheckStatus.FAIL: "[red]FAIL[/]",
}


class _State:
    config_path: Path | None = None


def _settings(overrides: dict[str, Any] | None = None) -> Settings:
    try:
        return load_settings(_State.config_path, overrides)
    except (ValidationError, FileNotFoundError) as exc:
        err_console.print(f"[red]Invalid configuration:[/] {exc}")
        raise typer.Exit(2) from exc


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"buckclips {buckclips.__version__}")
        raise typer.Exit()


@app.callback()
def main(
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", help="Project config file (default: ./buckclips.toml)."),
    ] = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version_callback, is_eager=True, help="Show version and exit."
        ),
    ] = False,
) -> None:
    """buckclips command group."""
    install_log_redaction()
    _State.config_path = config


@app.command()
def doctor() -> None:
    """Check ffmpeg, encoders, transcription backends and API keys."""
    checks = run_checks(_settings())
    table = Table(show_header=True, header_style="bold")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")
    for check in checks:
        detail = check.detail if not check.fix else f"{check.detail}\n[dim]fix: {check.fix}[/]"
        table.add_row(check.name, _STATUS_STYLE[check.status], detail)
    console.print(table)
    if any(c.status is CheckStatus.FAIL for c in checks):
        raise typer.Exit(1)


@config_app.command("show")
def config_show() -> None:
    """Print the effective settings (all layers merged) as JSON."""
    # Settings never contain secrets (keys come from env only), so a full dump is safe.
    console.print_json(json.dumps(_settings().model_dump(mode="json")))


RIGHTS_NOTICE = "[dim]Reminder: only clip content you own or have permission to use.[/]"


def _run_stages(
    ws: Workspace,
    settings: Settings,
    stages: tuple[Stage, ...],
    force: bool,
    resources: dict[str, Any] | None = None,
) -> dict[str, StageRecord]:
    """Run stages with a progress display; exit with a friendly message on failure."""
    try:
        with StageProgress(console) as progress:
            return run_pipeline(
                ws,
                settings,
                stages,
                force=[s.name for s in stages] if force else (),
                progress=progress,
                resources=resources,
            )
    except PipelineError as exc:
        cause = exc.__cause__
        if isinstance(cause, IngestError):
            err_console.print(f"[red]Error:[/] {redact(cause.message)}")
            if cause.hint:
                err_console.print(f"[dim]hint: {cause.hint}[/]")
        else:
            err_console.print(f"[red]Error:[/] {redact(str(exc))}")
        raise typer.Exit(1) from exc


def _confirm_llm_cost(ws: Workspace, settings: Settings, assume_yes: bool) -> None:
    """Show the LLM cost estimate and ask when it's above ``cost.confirm_above_usd``.

    Declining disables LLM ranking for this run (signal-only ranking is still produced).
    """
    est = estimate_cost(ws.root, settings)
    if not est["enabled"]:
        return
    if not est["ready"]:
        console.print(
            "[yellow]No API key for the LLM models[/]: clips will be ranked by "
            "signals only. Add a key to .env for better picks (see .env.example)."
        )
        return
    cap = settings.cost.max_usd_per_run
    cap_text = f", cap ${cap:.2f}" if cap > 0 else ", no cap"
    console.print(f"Estimated LLM cost: up to [bold]${est['total_usd']:.2f}[/]{cap_text}")
    if est["total_usd"] <= settings.cost.confirm_above_usd or assume_yes:
        return
    if not sys.stdin.isatty():
        console.print("[dim]non-interactive: continuing (the cost cap still applies)[/]")
        return
    if not typer.confirm("Continue with LLM ranking?", default=True):
        settings.detect.rank.enabled = False
        console.print("[dim]LLM ranking disabled for this run.[/]")


def _ts(t: float) -> str:
    h, rem = divmod(int(t), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _print_summary(ws: Workspace) -> None:
    """Show candidates and where to look, if detection has run."""
    from buckclips.models.candidates import Candidates, Selection
    from buckclips.pipeline import read_model

    sel_path = ws.path("selection.json")
    path = ws.path("candidates.json")
    if not path.exists():
        return
    cands: Candidates | Selection = read_model(path, Candidates)
    title = "Highlight candidates"
    if sel_path.exists():
        cands = read_model(sel_path, Selection)
        title = "Selected clips" + (" (LLM-ranked)" if cands.llm_used else " (signal-ranked)")
        if cands.partial_reason:
            console.print(f"[yellow]partial:[/] {cands.partial_reason}")
    table = Table(title=title, header_style="bold")
    for col in ("id", "start", "length", "score", "categories", "why (agreeing signals)"):
        table.add_column(col)
    for c in sorted([*cands.short, *cands.long], key=lambda c: (c.kind != "short", -c.score)):
        table.add_row(
            c.id,
            _ts(c.start),
            f"{c.end - c.start:.0f}s",
            f"{c.score:.2f}",
            ", ".join(c.categories) or "-",
            ", ".join(c.why.agreeing_signals) or "-",
        )
    console.print(table)
    for note in cands.notes:
        console.print(f"[dim]note: {note}[/]")
    console.print(
        f"Timeline: [link=file://{ws.path('timeline.html')}]{ws.path('timeline.html')}[/]"
    )
    _print_clips(ws)


def _apply_facecam(ws: Workspace, value: str | None) -> None:
    from buckclips.layout import set_facecam_override

    try:
        set_facecam_override(ws.root, value)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc


def _print_clips(ws: Workspace) -> None:
    """List rendered clips, if the render stage has run."""
    from buckclips.models import RenderedClips
    from buckclips.pipeline import read_model

    path = ws.path("clips/index.json")
    if not path.exists():
        return
    rendered = read_model(path, RenderedClips)
    cam_path = ws.path("facecam.json")
    if cam_path.exists():
        from buckclips.models import FacecamInfo

        cam = read_model(cam_path, FacecamInfo)
        if cam.found and cam.box is not None:
            b = cam.box
            console.print(f"Facecam ({cam.source}): {b.x:.3f},{b.y:.3f},{b.w:.3f},{b.h:.3f}"
                          + (f"  [dim]check: {ws.path(cam.debug_image)}[/]"
                             if cam.debug_image else ""))  # fmt: skip
        else:
            console.print(f"[dim]No facecam layout: {cam.reason}[/]")
    if rendered.clips:
        table = Table(title="Rendered clips", header_style="bold")
        for col in ("id", "format", "size", "length", "file"):
            table.add_column(col)
        for c in rendered.clips:
            file = ws.path(c.path)
            table.add_row(c.id, c.format.value, f"{c.width}x{c.height}", f"{c.duration:.0f}s",
                          f"[link=file://{file}]{c.path}[/]")  # fmt: skip
        console.print(table)
        gallery = ws.path("gallery.html")
        if gallery.exists():
            console.print(f"Watch them: [bold][link=file://{gallery}]{gallery}[/][/]")
        console.print(f"[dim]Edit plans/<id>.json and run `buckclips render {ws.root}` "
                      "to re-render just those clips.[/]")  # fmt: skip
    for note in rendered.notes:
        console.print(f"[dim]note: {note}[/]")


@app.command()
def ingest(
    source: Annotated[
        str, typer.Argument(help="Video URL (YouTube, Twitch, Kick, …) or local file.")
    ],
    chat: Annotated[
        Path | None,
        typer.Option(
            "--chat",
            exists=True,
            dir_okay=False,
            help="Chat replay file (TwitchDownloader JSON, yt-dlp live_chat.json, or JSONL).",
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Re-run even if cached.")] = False,
) -> None:
    """Download or read a source and prepare analysis media and chat."""
    settings = _settings()
    console.print(RIGHTS_NOTICE)
    ws = open_project(source, settings, chat_file=chat)
    console.print(f"Project: [bold]{ws.root}[/]")
    _run_stages(ws, settings, INGEST_STAGES, force)


@app.command()
def run(
    source: Annotated[str, typer.Argument(help="Video URL or local file.")],
    chat: Annotated[
        Path | None,
        typer.Option("--chat", exists=True, dir_okay=False, help="Chat replay file to import."),
    ] = None,
    until: Annotated[
        str | None, typer.Option("--until", help="Stop after this stage (e.g. transcribe).")
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Re-run all stages even if cached.")
    ] = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes", "-y", help="Don't ask before LLM spending (the cost cap still applies)."
        ),
    ] = False,
    max_cost: Annotated[
        float | None,
        typer.Option(
            "--max-cost",
            min=0,
            metavar="USD",
            help="LLM spend cap for this run, overriding cost.max_usd_per_run (0 = no cap).",
        ),
    ] = None,
    language: Annotated[
        str | None,
        typer.Option(
            "--language",
            "-l",
            metavar="CODE",
            help="Spoken language to transcribe, e.g. hi for Hindi/Hinglish or en "
            "(default: detected from samples across the stream).",
        ),
    ] = None,
    facecam: Annotated[
        str | None,
        typer.Option(
            "--facecam",
            metavar="X,Y,W,H|none|auto",
            help="Facecam rectangle as fractions (0.75,0,0.25,0.3) or source pixels; "
            "'none' disables facecam layouts, 'auto' returns to detection.",
        ),
    ] = None,
    max_height: Annotated[
        int | None,
        typer.Option(
            "--max-height",
            min=144,
            metavar="PX",
            help="Highest resolution downloaded and rendered, e.g. 720 or 1440 "
            "(default from config: 1080).",
        ),
    ] = None,
) -> None:
    """Run the pipeline on a source (re-uses cached stages)."""
    overrides: dict[str, Any] = {}
    if max_cost is not None:
        overrides["cost"] = {"max_usd_per_run": max_cost}
    if language is not None:
        overrides["transcribe"] = {"language": language.strip().lower()}
    if max_height is not None:
        overrides["ingest"] = {"max_height": max_height}
        overrides["render"] = {"max_height": max_height}
    settings = _settings(overrides)
    try:
        stages = stages_until(until)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc
    console.print(RIGHTS_NOTICE)
    ws = open_project(source, settings, chat_file=chat)
    console.print(f"Project: [bold]{ws.root}[/]")
    _apply_facecam(ws, facecam)
    meter = CostMeter(settings, ws.path("llm_calls.jsonl"))
    resources: dict[str, Any] = {"cost_meter": meter}

    names = [s.name for s in stages]
    split = names.index("detect.rank") if "detect.rank" in names else len(stages)
    records = _run_stages(ws, settings, stages[:split], force, resources)
    if split < len(stages):
        _confirm_llm_cost(ws, settings, yes)
        records |= _run_stages(ws, settings, stages[split:], force, resources)
    write_run_summary(ws, records, meter)
    _print_summary(ws)
    if meter.records:
        console.print(
            f"LLM cost this run: [bold]${meter.spent_usd:.4f}[/] "
            f"({len(meter.records)} calls, log: llm_calls.jsonl)"
        )
        if meter.unpriced_models:
            console.print(
                f"[yellow]Unpriced models (estimated conservatively):[/] "
                f"{', '.join(sorted(meter.unpriced_models))}"
            )


@app.command()
def render(
    target: Annotated[
        Path,
        typer.Argument(
            exists=True,
            help="A project folder, or one of its plan files (plans/<id>.json).",
        ),
    ],
    force: Annotated[
        bool, typer.Option("--force", help="Re-render every clip, even unchanged ones.")
    ] = False,
    facecam: Annotated[
        str | None,
        typer.Option(
            "--facecam",
            metavar="X,Y,W,H|none|auto",
            help="Facecam rectangle as fractions (0.75,0,0.25,0.3) or source pixels; "
            "'none' disables facecam layouts, 'auto' returns to detection.",
        ),
    ] = None,
) -> None:
    """Re-render a project's clips from its edit plans (after editing them by hand).

    Only clips whose plan changed are rendered again. If an edit reaches outside the
    media downloaded for a staged project, the missing range is fetched first.
    """
    from buckclips.ingest.ranges import RANGES
    from buckclips.layout import LAYOUT
    from buckclips.render import PLAN, RENDER

    root = target.resolve()
    if root.is_file():
        root = root.parent.parent  # <project>/plans/<id>.json
    ws = Workspace(root)
    if not ws.manifest_path.exists() or not ws.path("plans/index.json").exists():
        err_console.print(
            f"[red]Error:[/] {target} is not a project with edit plans. Run "
            "`buckclips run <source>` first."
        )
        raise typer.Exit(2)
    settings = _settings()
    if force:
        index = ws.path("clips/index.json")
        index.unlink(missing_ok=True)  # forget render keys so every clip re-renders
    stages: tuple[Stage, ...] = (RANGES, RENDER)
    if facecam is not None:
        # A new facecam changes layouts, so plans are made again (hand edits to the
        # affected plans are replaced).
        _apply_facecam(ws, facecam)
        stages = (LAYOUT, PLAN, RANGES, RENDER)
    _run_stages(ws, settings, stages, force=False)
    _print_clips(ws)


@app.command()
def gallery(
    target: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="A project folder.")],
    open_page: Annotated[
        bool, typer.Option("--open", help="Open the page in your web browser.")
    ] = False,
    serve: Annotated[
        bool,
        typer.Option(
            "--serve", help="Serve it on 127.0.0.1 (videos play and seek in any browser)."
        ),
    ] = False,
    port: Annotated[int, typer.Option("--port", help="Port for --serve (0 = any free).")] = 0,
) -> None:
    """(Re)build a project's gallery.html: watch, check and copy every clip."""
    import signal
    import webbrowser

    from buckclips.package import build_gallery, build_live_gallery
    from buckclips.package.serve import make_server

    ws = Workspace(target)
    if not ws.manifest_path.exists():
        err_console.print(f"[red]Error:[/] {target} is not a buckclips project.")
        raise typer.Exit(2)
    # A live session shows the clips made while live; a VOD project its clips.
    path = build_live_gallery(ws) if ws.path("live/clips.json").exists() else build_gallery(ws)
    if path is None:
        err_console.print("[red]Error:[/] no rendered clips yet. Run `buckclips run` first.")
        raise typer.Exit(1)
    console.print(f"Gallery: [bold][link=file://{path}]{path}[/][/]")
    if serve:
        server = make_server(ws.root, port)
        url = f"http://127.0.0.1:{server.server_address[1]}/gallery.html"
        console.print(f"Serving at [bold][link={url}]{url}[/][/] (Ctrl+C to stop)")
        if open_page:
            webbrowser.open(url)

        # Stop cleanly on SIGTERM too (a plain `kill`, an app closing its child
        # process), not only on Ctrl+C.
        def _stop(signum: int, frame: object) -> None:
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, _stop)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    elif open_page:
        webbrowser.open(Path(path).as_uri())


@app.command()
def live(
    url: Annotated[
        str | None,
        typer.Argument(help="Live stream URL (YouTube Live, Twitch). Omit with --obs."),
    ] = None,
    obs: Annotated[
        bool,
        typer.Option("--obs", help="Record what OBS streams to this computer (any platform)."),
    ] = False,
    minutes: Annotated[
        float | None,
        typer.Option("--minutes", min=0.1, help="Stop after this many minutes of stream."),
    ] = None,
    max_height: Annotated[
        int | None,
        typer.Option("--max-height", min=144, metavar="PX", help="Highest resolution recorded."),
    ] = None,
    chat: Annotated[
        str | None,
        typer.Option(
            "--chat",
            metavar="URL",
            help="Live chat to follow (Twitch channel or YouTube live URL). Automatic for "
            "a live URL; use it with --obs for the platform you stream to.",
        ),
    ] = None,
    no_chat: Annotated[bool, typer.Option("--no-chat", help="Don't follow live chat.")] = False,
    no_clips: Annotated[
        bool, typer.Option("--no-clips", help="Only record; don't make clips while live.")
    ] = False,
) -> None:
    """Record a live stream and its chat, and clip it while it runs (live clipping L1–L3)."""
    import threading
    from datetime import datetime

    from rich.live import Live

    from buckclips.live import Recorder, open_session, rtmp_url
    from buckclips.media import find_tools
    from buckclips.models import LiveSession

    if (url is None) == (not obs):
        err_console.print("[red]Error:[/] give a live URL, or use --obs (not both).")
        raise typer.Exit(2)
    overrides: dict[str, Any] = {}
    if max_height is not None:
        overrides["ingest"] = {"max_height": max_height}
    settings = _settings(overrides)
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    source = rtmp_url(settings.live.rtmp_port) if obs else str(url)
    console.print(RIGHTS_NOTICE)
    label = "obs" if obs else None
    found_platform, found_page = "", None
    if not obs:
        # Look the stream up before creating anything: a bad or ended link fails here
        # with a clear message and no empty session folder, and the folder gets the
        # channel's name instead of a video id.
        from buckclips.ingest import IngestError
        from buckclips.live import resolve_live

        try:
            found = resolve_live(source, settings)
        except IngestError as exc:
            err_console.print(f"[red]Error:[/] {redact(exc.message)}")
            if exc.hint:
                err_console.print(f"[dim]hint: {exc.hint}[/]")
            raise typer.Exit(1) from exc
        label = found.channel
        found_platform, found_page = found.platform, found.page_url
        console.print(f"Live: [bold]{found.title}[/]" + (f" ({found.channel})" if found.channel
                                                          else ""))  # fmt: skip
    # Local time in the folder name: it's for people, and UTC looks wrong after midnight.
    ws = open_session(source, settings, datetime.now().astimezone(), label)
    console.print(f"Session: [bold]{ws.root}[/]")
    if obs:
        console.print(
            "In OBS: Settings → Stream → Service [bold]Custom[/], Server "
            f"[bold]rtmp://127.0.0.1:{settings.live.rtmp_port}/live[/], Stream Key "
            "[bold]stream[/]. Then Start Streaming. (Only this computer can connect.)"
        )

    stop = threading.Event()
    chat_started = None
    chat_url = chat or (None if obs else (found_page or source))
    if chat_url and not no_chat:
        from buckclips.live.chat import start_chat

        chat_started = start_chat(ws, settings, chat_url, found_platform, stop,
                                  lambda msg: console.print(f"[yellow]chat:[/] {msg}"))  # fmt: skip
        if chat_started is None:
            console.print(f"[dim]No live chat reader for {chat_url}; recording without chat.[/]")

    def status(s: LiveSession) -> str:
        if chat_started is not None:
            s.chat_messages = chat_started[0].count
        h, rem = divmod(int(s.recorded_s), 3600)
        m, sec = divmod(rem, 60)
        dot = {"recording": "[red]●[/] REC", "reconnecting": "[yellow]●[/] reconnecting"}.get(
            s.status, f"[dim]●[/] {s.status}"
        )
        gaps = f" · {len(s.gaps)} reconnect(s)" if s.gaps else ""
        chat_part = f" · {s.chat_messages} chat" if chat_started is not None else ""
        return (f"{dot}  {h}:{m:02d}:{sec:02d} recorded · {s.segments} segments{chat_part} · "
                f"{s.disk_bytes / 1e9:.2f} GB{gaps}   [dim]Ctrl+C to stop[/]")  # fmt: skip

    clipper = None
    recording_done = threading.Event()
    abort = threading.Event()
    clip_thread = None
    if settings.live.clip_while_live and not no_clips:
        from buckclips.live.clipper import LiveClipper
        from buckclips.models import LiveClip

        def on_clip(c: LiveClip) -> None:
            at = f"{int(c.start // 60)}:{int(c.start % 60):02d}"
            if c.kind == "draft" and c.status == "ready":
                console.print(f"[green]✂ draft[/] {c.id} ({c.trigger} spike, from {at}): "
                              f"{c.title or ''}  [dim]{ws.path(c.video or '')}[/]")  # fmt: skip
            elif c.kind == "final" and c.status == "ready":
                console.print(f"[bold green]✂ clip[/] {c.id} (from {at}): {c.title or ''}  "
                              f"[dim]{ws.path(c.video or '')}[/]")  # fmt: skip
            elif c.kind == "draft":
                console.print(f"[dim]  draft {c.id}: {c.status}"
                              + (f" ({c.note})" if c.note else "") + "[/]")  # fmt: skip

        clipper = LiveClipper(ws, settings, tools, on_clip=on_clip,
                              warn=lambda m: console.print(f"[yellow]clips:[/] {m}"))  # fmt: skip
        clip_thread = threading.Thread(target=clipper.run, args=(recording_done, abort),
                                       name="live-clips", daemon=True)  # fmt: skip
        clip_thread.start()
        if sys.stdin.isatty():
            clip_s = settings.live.manual_clip_s
            live_clipper = clipper

            def keys() -> None:
                # "Clip that!": each Enter saves the last clip_s seconds.
                for _line in sys.stdin:
                    if recording_done.is_set():
                        return
                    live_clipper.request_clip(clip_s)
                    console.print(f"[green]✂ clipping the last {clip_s:g} s…[/]")

            threading.Thread(target=keys, name="clip-keys", daemon=True).start()
            console.print(f"[dim]Press Enter any time to clip the last {clip_s:g} s.[/]")

    with Live(console=console, refresh_per_second=2, transient=True) as view:

        def on_event(kind: str, s: LiveSession) -> None:
            if kind.startswith("warning:"):
                console.print(f"[yellow]warning:[/] {kind.split(':', 1)[1]}")
            view.update(status(s))

        recorder = Recorder(ws, settings, source, "rtmp" if obs else "url", tools,
                            on_event=on_event,
                            max_duration_s=minutes * 60 if minutes else None)  # fmt: skip
        result: list[LiveSession] = []
        worker = threading.Thread(target=lambda: result.append(recorder.run(stop)), daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                worker.join(0.5)
        except KeyboardInterrupt:
            stop.set()
            console.print("[dim]stopping: finishing the current segment…[/]")
            worker.join(30)
    stop.set()  # also ends the chat reader
    recording_done.set()
    if chat_started is not None:
        chat_started[1].join(10)
    if clip_thread is not None:
        console.print("[dim]Reviewing the last stretch of the stream for clips… "
                      "(Ctrl+C to skip)[/]")  # fmt: skip
        try:
            while clip_thread.is_alive():
                clip_thread.join(0.5)
        except KeyboardInterrupt:
            abort.set()
            clip_thread.join(30)
    if not result:
        err_console.print("[red]Error:[/] the recorder did not finish cleanly.")
        raise typer.Exit(1)
    s = result[0]
    if chat_started is not None:
        from buckclips.pipeline import write_model

        s.chat_messages = chat_started[0].count
        write_model(ws.path("live/session.json"), s)
    console.print(status(s).split("   ")[0])
    missed = sum(g.end - g.start for g in s.gaps)
    if missed >= 1:
        got = s.recorded_s - missed
        msg = (f"Recorded {got / 60:.1f} of {s.recorded_s / 60:.1f} minutes; "
               f"{missed / 60:.1f} min missed while the stream was unreachable.")  # fmt: skip
        console.print(f"[yellow]{msg}[/]")
    console.print(f"Ended: {s.end_reason}. Recording: [bold]{ws.path('live')}[/]")
    console.print(f"[dim]Best of the whole stream (full quality, ranked together): "
                  f"buckclips best-of {ws.root}[/]")  # fmt: skip
    if clipper is not None:
        made = clipper.clips.clips
        ready = [c for c in made if c.status in ("ready", "confirmed")]
        drafts = sum(1 for c in ready if c.kind == "draft")
        console.print(f"Clips: [bold]{len(ready) - drafts}[/] final, {drafts} drafts kept"
                      f" · AI spend ${clipper.clips.spent_usd:.3f}"
                      f" · list: {ws.path('live/clips.json')}")  # fmt: skip


@app.command()
def clip(
    session: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="A live session folder.")
    ],
    last: Annotated[
        float | None,
        typer.Option(
            "--last", min=5, max=600, help="Seconds to keep (default live.manual_clip_s)."
        ),
    ] = None,
) -> None:
    """'Clip that!': save the last seconds of a live session as a clip."""
    import time

    from buckclips.live.clipper import REQUESTS_DIR, LiveClipper
    from buckclips.media import find_tools
    from buckclips.models import LiveSession
    from buckclips.pipeline import read_model

    ws = Workspace(session)
    path = ws.path("live/session.json")
    if not path.exists():
        err_console.print(f"[red]Error:[/] {session} is not a live session.")
        raise typer.Exit(2)
    settings = _settings()
    seconds = last or settings.live.manual_clip_s
    state = read_model(path, LiveSession)
    running = state.status in ("starting", "recording", "reconnecting") and (
        time.time() - path.stat().st_mtime < 60
    )
    if running:
        # The running `buckclips live` makes it, so it stays the only writer.
        req = ws.path(REQUESTS_DIR)
        req.mkdir(parents=True, exist_ok=True)
        (req / f"{time.time_ns()}.json").write_text(json.dumps({"seconds": seconds}))
        console.print(f"✂ Asked the live session to clip the last {seconds:g} s; it appears "
                      "in its terminal and in live/clips.json.")  # fmt: skip
        return
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    made = LiveClipper(ws, settings, tools).clip_now(seconds)
    if made is None or made.video is None:
        err_console.print("[red]Error:[/] nothing was recorded to clip.")
        raise typer.Exit(1)
    console.print(f"✂ {made.id}: {made.title or ''}  [bold]{ws.path(made.video)}[/]")


@app.command(name="best-of")
def best_of(
    session: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="A finished live session.")
    ],
    open_page: Annotated[
        bool, typer.Option("--open", help="Open the clips in your browser when done.")
    ] = False,
) -> None:
    """Rank a whole finished live stream together and render its best clips in full quality."""
    from buckclips.live.bestof import build_best_of
    from buckclips.media import find_tools
    from buckclips.models import LiveSession
    from buckclips.pipeline import read_model

    ws = Workspace(session)
    path = ws.path("live/session.json")
    if not path.exists():
        err_console.print(f"[red]Error:[/] {session} is not a live session.")
        raise typer.Exit(2)
    state = read_model(path, LiveSession)
    if state.status in ("starting", "recording", "reconnecting"):
        err_console.print("[yellow]This session still looks live; the best-of covers what's "
                          "recorded so far.[/]")  # fmt: skip
    settings = _settings()
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    try:
        with StageProgress(console) as progress:
            project = build_best_of(ws, settings, tools, progress=progress,
                                    note=lambda m: console.print(f"[dim]{m}[/]"))  # fmt: skip
    except PipelineError as exc:
        err_console.print(f"[red]Error:[/] {redact(str(exc))}")
        raise typer.Exit(1) from exc
    if project is None:
        err_console.print("[red]Error:[/] nothing was recorded in this session.")
        raise typer.Exit(1)
    _print_clips(project)
    if open_page:
        import webbrowser

        gallery_path = project.path("gallery.html")
        if gallery_path.exists():
            webbrowser.open(gallery_path.as_uri())
