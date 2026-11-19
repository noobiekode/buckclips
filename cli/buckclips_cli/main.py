"""Typer application: the `buckclips` command."""

from __future__ import annotations

import typer

import buckclips

app = typer.Typer(
    name="buckclips",
    help="AI clipper for gaming streams and VODs. Only clip content you have the rights to.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"buckclips {buckclips.__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True, help="Show version and exit."
    ),
) -> None:
    """buckclips command group."""
