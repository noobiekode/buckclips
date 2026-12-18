"""Typer application: the `buckclips` command."""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, TypeVar

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

import buckclips
from buckclips.config import Settings, load_settings
from buckclips.doctor import CheckStatus, run_checks
from buckclips.ingest import INGEST_STAGES, IngestError
from buckclips.models import StageRecord
from buckclips.pipeline import PipelineError, Stage, Workspace, run_pipeline
from buckclips.pipeline.stages import stages_until
from buckclips.project import open_project
from buckclips.redact import install_log_redaction, redact
from buckclips_cli.progress import PhasedProgress, StageProgress

T = TypeVar("T")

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


def _utf8_console() -> None:
    """Write UTF-8 on Windows, whose consoles default to a legacy code page (cp1252).

    Otherwise printing "→", a Hindi title or an emoji crashes the command
    (UnicodeEncodeError); characters the console can't show are replaced instead.
    """
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(Exception):
                reconfigure(encoding="utf-8", errors="replace")


_utf8_console()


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
    from buckclips.apikeys import load_into_environ

    load_into_environ()  # keys saved in Settings → API keys (the system keychain)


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
    # Keys come from the environment only; the one setting that can hold a password
    # (a download proxy) is masked.
    data = _settings().model_dump(mode="json")
    if data["ingest"].get("proxy"):
        data["ingest"]["proxy"] = "[set]"
    console.print_json(json.dumps(data))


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


def _approve_cost(est: dict[str, Any], settings: Settings, assume_yes: bool) -> bool:
    """Show the LLM cost estimate; ask when it's above ``cost.confirm_above_usd``.

    Returning False ranks clips by signals only for this run.
    """
    cap = settings.cost.max_usd_per_run
    cap_text = f", cap ${cap:.2f}" if cap > 0 else ", no cap"
    console.print(f"Estimated LLM cost: up to [bold]${est['total_usd']:.2f}[/]{cap_text}")
    if est["total_usd"] <= settings.cost.confirm_above_usd or assume_yes:
        return True
    if not sys.stdin.isatty():
        console.print("[dim]non-interactive: continuing (the cost cap still applies)[/]")
        return True
    if not typer.confirm("Continue with LLM ranking?", default=True):
        console.print("[dim]LLM ranking disabled for this run.[/]")
        return False
    return True


def _guard(fn: Callable[[], T]) -> T:
    """Run ``fn``; turn a pipeline failure into a friendly message and exit code 1."""
    try:
        return fn()
    except PipelineError as exc:
        cause = exc.__cause__
        if isinstance(cause, IngestError):
            err_console.print(f"[red]Error:[/] {redact(cause.message)}")
            if cause.hint:
                err_console.print(f"[dim]hint: {cause.hint}[/]")
        else:
            err_console.print(f"[red]Error:[/] {redact(str(exc))}")
        raise typer.Exit(1) from exc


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
    preset: Annotated[
        str | None,
        typer.Option("--preset", help="Game/genre preset: default, fps, moba, horror, chatting."),
    ] = None,
    clip_length: Annotated[
        str | None,
        typer.Option("--clip-length", help="Shorts length: short (12-35 s), medium, long, auto."),
    ] = None,
    no_long: Annotated[
        bool, typer.Option("--no-long", help="Only make shorts (no 5-10 min long cuts).")
    ] = False,
    from_time: Annotated[
        str | None,
        typer.Option(
            "--from",
            metavar="TIME",
            help="Only clip the video from here on: 1:20:00, 80:00, 4800 or 1h20m.",
        ),
    ] = None,
    to_time: Annotated[
        str | None,
        typer.Option("--to", metavar="TIME", help="Only clip the video up to here."),
    ] = None,
    find: Annotated[
        str | None,
        typer.Option(
            "--find",
            metavar="TEXT",
            help='A moment to look for first, in your words: "when I clutch the 1v4", '
            '"the Lord Byron story".',
        ),
    ] = None,
    safe_zone: Annotated[
        str | None,
        typer.Option(
            "--safe-zone",
            help="Keep shorts' captions clear of these apps' buttons: all, tiktok, shorts, "
            "reels or none (default: captions.safe_zone).",
        ),
    ] = None,
) -> None:
    """Run the pipeline on a source (re-uses cached stages)."""
    from buckclips.actions import open_source, run_overrides, run_source

    try:
        overrides = run_overrides(
            max_cost=max_cost,
            language=language,
            max_height=max_height,
            preset=preset,
            clip_length=clip_length,
            long_cuts=False if no_long else None,
            safe_zone=safe_zone,
            find=find,
            from_time=from_time,
            to_time=to_time,
        )
    except ValueError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc
    settings = _settings(overrides)
    try:
        stages = stages_until(until)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc
    console.print(RIGHTS_NOTICE)
    try:
        ws = open_source(source, settings, chat_file=chat, facecam=facecam)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc
    console.print(f"Project: [bold]{ws.root}[/]")
    with PhasedProgress(console) as progress:
        result = _guard(
            lambda: run_source(
                ws,
                settings,
                stages,
                force=force,
                progress=progress,
                before_rank=progress.pause,
                approve_cost=lambda est: _approve_cost(est, settings, yes),
            )
        )
    meter = result.meter
    _print_summary(ws)
    if meter is not None and meter.records:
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
    from buckclips.actions import rerender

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
    try:
        with StageProgress(console) as progress:
            _guard(lambda: rerender(ws, settings, force=force, facecam=facecam,
                                    progress=progress))  # fmt: skip
    except ValueError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc
    _print_clips(ws)


@app.command()
def caption(
    source: Annotated[str, typer.Argument(help="A video link or a local video file.")],
    shape: Annotated[
        str,
        typer.Option(
            "--shape",
            help="short: reframe to 9:16 (facecam layouts, safe zones); long: a 16:9 cut.",
        ),
    ] = "short",
    srt: Annotated[bool, typer.Option("--srt", help="Also write subtitles.srt.")] = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            "-y",
            help="Accepted like on `run`; caption never asks (its only AI use is a title).",
        ),
    ] = False,
) -> None:
    """Caption a whole video: transcribe it and burn word-by-word captions into it.

    No moments are picked: the whole video becomes one clip, with a title and
    thumbnail. Best for videos up to a few minutes.
    """
    from buckclips.tools import caption_whole_video, subtitles

    if shape not in ("short", "long"):
        err_console.print("[red]Error:[/] --shape is short or long")
        raise typer.Exit(2)
    settings = _settings()
    console.print(RIGHTS_NOTICE)
    ws = _guard(lambda: open_project(source, settings))
    with StageProgress(console) as progress:
        _guard(
            lambda: caption_whole_video(
                ws,
                settings,
                "short" if shape == "short" else "long",
                progress=progress,
            )
        )
    if srt:
        console.print(f"Subtitles: {subtitles(ws, 'srt')}")
    _print_clips(ws)


@app.command()
def subtitles(
    target: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="A project folder.")],
    clip: Annotated[
        str | None,
        typer.Option("--clip", help="A clip id (s01, …): subtitles in that clip's time."),
    ] = None,
    vtt: Annotated[bool, typer.Option("--vtt", help="WebVTT instead of SRT.")] = False,
) -> None:
    """Export subtitles (SRT or WebVTT) for a project's video, or for one clip."""
    from buckclips.tools import subtitles as write_subtitles

    try:
        out = write_subtitles(Workspace(target.resolve()), "vtt" if vtt else "srt", clip)
    except FileNotFoundError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc
    console.print(str(out))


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
    language: Annotated[
        str | None,
        typer.Option(
            "--language",
            "-l",
            metavar="CODE",
            help="Spoken language, e.g. hi for Hindi (detection can miss it under game sound).",
        ),
    ] = None,
    facecam: Annotated[
        str | None,
        typer.Option(
            "--facecam",
            metavar="X,Y,W,H|none",
            help="The facecam as fractions (0.75,0,0.25,0.3), or none; detected when left out.",
        ),
    ] = None,
) -> None:
    """Record a live stream and its chat, and clip it while it runs."""
    import threading

    from rich.live import Live

    from buckclips.ingest import IngestError
    from buckclips.live.run import LiveOptions, LiveRun
    from buckclips.media import find_tools
    from buckclips.models import LiveClip, LiveSession

    if (url is None) == (not obs):
        err_console.print("[red]Error:[/] give a live URL, or use --obs (not both).")
        raise typer.Exit(2)
    overrides: dict[str, Any] = {}
    if max_height is not None:
        overrides["ingest"] = {"max_height": max_height}
    if language:
        overrides["transcribe"] = {"language": language.strip().lower()}
    if facecam:
        from buckclips.layout.stage import parse_facecam_arg

        try:
            parse_facecam_arg(facecam)
        except ValueError as exc:
            err_console.print(f"[red]Error:[/] {exc}")
            raise typer.Exit(2) from exc
    settings = _settings(overrides)
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    console.print(RIGHTS_NOTICE)
    view_ref: list[Live] = []

    def status(s: LiveSession) -> str:
        h, rem = divmod(int(s.recorded_s), 3600)
        m, sec = divmod(rem, 60)
        dot = {"recording": "[red]●[/] REC", "reconnecting": "[yellow]●[/] reconnecting"}.get(
            s.status, f"[dim]●[/] {s.status}"
        )
        gaps = f" · {len(s.gaps)} reconnect(s)" if s.gaps else ""
        chat_part = f" · {s.chat_messages} chat" if s.chat_messages else ""
        return (f"{dot}  {h}:{m:02d}:{sec:02d} recorded · {s.segments} segments{chat_part} · "
                f"{s.disk_bytes / 1e9:.2f} GB{gaps}   [dim]Ctrl+C to stop[/]")  # fmt: skip

    def on_status(s: LiveSession) -> None:
        if view_ref:
            view_ref[0].update(status(s))

    def on_clip(c: LiveClip) -> None:
        at = f"{int(c.start // 60)}:{int(c.start % 60):02d}"
        path = live_run.ws.path(c.video or "") if live_run.ws else c.video
        if c.status == "ready" and c.kind in ("draft", "manual"):
            label = "draft" if c.kind == "draft" else "your clip"
            how = f"{c.trigger} spike, " if c.kind == "draft" else ""
            console.print(f"[green]✂ {label}[/] {c.id} ({how}from {at}): {c.title or ''}  "
                          f"[dim]{path}[/]")  # fmt: skip
        elif c.kind == "final" and c.status == "ready":
            console.print(f"[bold green]✂ clip[/] {c.id} (from {at}): {c.title or ''}  "
                          f"[dim]{path}[/]")  # fmt: skip
        elif c.kind == "draft":
            console.print(f"[dim]  draft {c.id}: {c.status}"
                          + (f" ({c.note})" if c.note else "") + "[/]")  # fmt: skip

    def on_message(level: str, text: str) -> None:
        style = "yellow" if level == "warning" else "dim"
        console.print(f"[{style}]{text}[/]")

    live_run = LiveRun(settings, tools,
                  LiveOptions(source=url, obs=obs, minutes=minutes, chat=chat, no_chat=no_chat,
                              no_clips=no_clips, facecam=facecam),
                  on_status=on_status, on_clip=on_clip, on_message=on_message)  # fmt: skip
    try:
        ws = live_run.prepare()
    except IngestError as exc:
        err_console.print(f"[red]Error:[/] {redact(exc.message)}")
        if exc.hint:
            err_console.print(f"[dim]hint: {exc.hint}[/]")
        raise typer.Exit(1) from exc
    if live_run.found is not None:
        channel = f" ({live_run.found.channel})" if live_run.found.channel else ""
        console.print(f"Live: [bold]{live_run.found.title}[/]{channel}")
    console.print(f"Session: [bold]{ws.root}[/]")
    if obs:
        console.print(
            "In OBS: Settings → Stream → Service [bold]Custom[/], Server "
            f"[bold]rtmp://127.0.0.1:{settings.live.rtmp_port}/live[/], Stream Key "
            "[bold]stream[/]. Then Start Streaming. (Only this computer can connect.)"
        )
    live_run.start()
    if live_run.clipper is not None and sys.stdin.isatty():
        clip_s = settings.live.manual_clip_s

        def keys() -> None:
            # "Clip that!": each Enter saves the last clip_s seconds.
            for _line in sys.stdin:
                if not live_run.recording:
                    return
                live_run.request_clip(clip_s)
                console.print(f"[green]✂ clipping the last {clip_s:g} s…[/]")

        threading.Thread(target=keys, name="clip-keys", daemon=True).start()
        console.print(f"[dim]Press Enter any time to clip the last {clip_s:g} s.[/]")

    with Live(console=console, refresh_per_second=2, transient=True) as view:
        view_ref.append(view)
        try:
            while not live_run.wait(0.5):
                pass
        except KeyboardInterrupt:
            live_run.stop()
            console.print("[dim]stopping: finishing the current segment…[/]")
            live_run.wait(30)
    view_ref.clear()
    live_run.end_recording()
    if live_run.reviewing():
        console.print("[dim]Reviewing the last stretch of the stream for clips… "
                      "(Ctrl+C to skip)[/]")  # fmt: skip
        try:
            while live_run.reviewing():
                threading.Event().wait(0.5)
        except KeyboardInterrupt:
            live_run.abort_review()
    s = live_run.finish()
    if s is None:
        err_console.print("[red]Error:[/] the recorder did not finish cleanly.")
        raise typer.Exit(1)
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
    if live_run.clipper is not None:
        made = live_run.clipper.clips.clips
        ready = [c for c in made if c.status in ("ready", "confirmed")]
        drafts = sum(1 for c in ready if c.kind == "draft")
        console.print(f"Clips: [bold]{len(ready) - drafts}[/] final or yours, {drafts} drafts "
                      f"kept · AI spend ${live_run.clipper.clips.spent_usd:.3f} · "
                      f"gallery: buckclips gallery {ws.root} --serve --open")  # fmt: skip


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
    from buckclips.actions import clip_finished_session, live_session_running, request_live_clip

    ws = Workspace(session)
    if not ws.path("live/session.json").exists():
        err_console.print(f"[red]Error:[/] {session} is not a live session.")
        raise typer.Exit(2)
    settings = _settings()
    seconds = last or settings.live.manual_clip_s
    if live_session_running(ws):
        # The running `buckclips live` makes it, so it stays the only writer.
        request_live_clip(ws, seconds)
        console.print(f"✂ Asked the live session to clip the last {seconds:g} s; it appears "
                      "in its terminal and in live/clips.json.")  # fmt: skip
        return
    made = clip_finished_session(ws, settings, seconds)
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
    from buckclips import actions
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
    with StageProgress(console) as progress:
        project = _guard(
            lambda: actions.best_of(
                ws, settings, progress=progress, note=lambda m: console.print(f"[dim]{m}[/]")
            )
        )
    if project is None:
        err_console.print("[red]Error:[/] nothing was recorded in this session.")
        raise typer.Exit(1)
    _print_clips(project)
    if open_page:
        import webbrowser

        gallery_path = project.path("gallery.html")
        if gallery_path.exists():
            webbrowser.open(gallery_path.as_uri())


@app.command()
def serve(
    port: Annotated[
        int, typer.Option("--port", "-p", help="Port on 127.0.0.1 (0 = any free port).")
    ] = 8765,
    announce: Annotated[
        bool,
        typer.Option(
            "--announce",
            help="Print one JSON line with the port once listening (for scripts).",
        ),
    ] = False,
    open_page: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the UI in your web browser.")
    ] = True,
    build_ui: Annotated[
        bool, typer.Option("--build-ui", help="(Re)build the web UI from web/ first.")
    ] = False,
    host: Annotated[
        str,
        typer.Option(
            "--host",
            help="Address to listen on. Keep 127.0.0.1 unless inside a container "
            "(Docker: 0.0.0.0 and publish the port to 127.0.0.1 only).",
        ),
    ] = "127.0.0.1",
    allow_host: Annotated[
        list[str] | None,
        typer.Option(
            "--allow-host",
            help="Extra host name the server answers to (e.g. a LAN name). There is no "
            "login: anyone who can reach it can use it.",
        ),
    ] = None,
    mcp_http: Annotated[
        bool,
        typer.Option(
            "--mcp",
            help="Also serve MCP over HTTP at /mcp, for AI agents "
            "(claude mcp add --transport http buckclips http://localhost:8765/mcp).",
        ),
    ] = False,
    dev_origin: Annotated[
        list[str] | None,
        typer.Option(
            "--dev-origin",
            help="Another origin allowed to use the API, e.g. http://localhost:3000 for "
            "the UI's dev server.",
        ),
    ] = None,
) -> None:
    """Start the local web app: paste links, watch progress, browse and edit clips.

    It listens on 127.0.0.1 only; nothing on your network can reach it. When the
    environment has BUCKCLIPS_LAUNCH_TOKEN (a launcher or script can set it), every request
    must carry that token.
    """
    import json
    import os
    import socket
    import threading
    import webbrowser

    import uvicorn

    from buckclips_server import create_app
    from buckclips_server.app import find_ui_dir
    from buckclips_server.ui import UIBuildError, web_dir
    from buckclips_server.ui import build_ui as do_build

    settings = _settings()  # fail early on a bad config
    if build_ui or (find_ui_dir() is None and web_dir() is not None):
        try:
            do_build(lambda m: console.print(f"[dim]{m}[/]"))
        except UIBuildError as exc:
            err_console.print(f"[yellow]Web UI not built:[/] {exc}")
    console.print(RIGHTS_NOTICE)
    from buckclips_server.app import LOCAL_HOSTS

    hosts = LOCAL_HOSTS | {h.strip().lower() for h in allow_host or () if h.strip()}
    # Taken out of the environment so job processes and FFmpeg never inherit it.
    token = os.environ.pop("BUCKCLIPS_LAUNCH_TOKEN", None) or None
    # Bind here rather than in uvicorn, so the real port is known when --port is 0.
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            # Windows' SO_REUSEADDR would let two servers share a port.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        err_console.print(f"[red]Error:[/] can't listen on port {port}: {exc}. Try --port.")
        raise typer.Exit(1) from exc
    port = sock.getsockname()[1]
    app_ = create_app(
        _State.config_path,
        extra_origins=tuple(dev_origin or ()),
        hosts=hosts,
        app_url=f"http://127.0.0.1:{port}",
        launch_token=token,
        mcp_http=mcp_http,
    )
    url = f"http://127.0.0.1:{port}/"
    console.print(
        f"buckclips is running at [bold][link={url}]{url}[/][/]  [dim](Ctrl+C to stop)[/]"
    )
    console.print(f"[dim]Projects: {settings.paths.workspace_root.expanduser().resolve()}[/]")
    if mcp_http:
        console.print(f"[dim]MCP for AI agents: {url}mcp[/]")
    if announce:
        # The socket is bound, so connections queue until uvicorn accepts them.
        print(json.dumps({"event": "listening", "port": port}), flush=True)
    if open_page and token is None:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    config = uvicorn.Config(
        # Open pages keep event streams (SSE) open forever: don't wait for them on exit.
        app_,
        log_level="warning",
        timeout_graceful_shutdown=3,
    )
    uvicorn.Server(config).run(sockets=[sock])


@app.command()
def mcp() -> None:
    """Run an MCP server (stdio) so AI agents like Claude can make and edit clips.

    Add it to Claude Code with:
    claude mcp add buckclips -- uv run --directory <this folder> buckclips mcp
    """
    import logging

    from buckclips_server.mcp_server import run_mcp

    # stdout carries the protocol: everything else goes to stderr.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    run_mcp(_State.config_path)
