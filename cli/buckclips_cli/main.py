"""Typer application: the `buckclips` command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

import buckclips
from buckclips.config import Settings, load_settings
from buckclips.doctor import CheckStatus, run_checks
from buckclips.ingest import INGEST_STAGES, IngestError
from buckclips.pipeline import PipelineError, Stage, Workspace, run_pipeline
from buckclips.pipeline.stages import stages_until
from buckclips.project import open_project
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


def _settings() -> Settings:
    try:
        return load_settings(_State.config_path)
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


def _run_stages(ws: Workspace, settings: Settings, stages: tuple[Stage, ...], force: bool) -> None:
    console.print(f"Project: [bold]{ws.root}[/]")
    try:
        with StageProgress(console) as progress:
            run_pipeline(
                ws,
                settings,
                stages,
                force=[s.name for s in stages] if force else (),
                progress=progress,
            )
    except PipelineError as exc:
        cause = exc.__cause__
        if isinstance(cause, IngestError):
            err_console.print(f"[red]Error:[/] {cause.message}")
            if cause.hint:
                err_console.print(f"[dim]hint: {cause.hint}[/]")
        else:
            err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(1) from exc
    _print_summary(ws)


def _ts(t: float) -> str:
    h, rem = divmod(int(t), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _print_summary(ws: Workspace) -> None:
    """Show candidates and where to look, if detection has run."""
    from buckclips.models.candidates import Candidates
    from buckclips.pipeline import read_model

    path = ws.path("candidates.json")
    if not path.exists():
        return
    cands = read_model(path, Candidates)
    table = Table(title="Highlight candidates", header_style="bold")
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
) -> None:
    """Run the pipeline on a source (re-uses cached stages)."""
    settings = _settings()
    try:
        stages = stages_until(until)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(2) from exc
    console.print(RIGHTS_NOTICE)
    ws = open_project(source, settings, chat_file=chat)
    _run_stages(ws, settings, stages, force)
