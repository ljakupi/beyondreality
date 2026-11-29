"""The `br` command line: the only layer that talks to the terminal."""

from typing import Annotated

import typer

from brstudio import __version__

app = typer.Typer(
    name="br",
    help="Beyond Reality Studio: take a documentary from an idea to a published video.",
    no_args_is_help=True,
    add_completion=False,
)


def _print_version(value: bool) -> None:
    """Print the package version and exit, for the eager --version option."""
    if value:
        typer.echo(f"br {__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Beyond Reality Studio: take a documentary from an idea to a published video."""
