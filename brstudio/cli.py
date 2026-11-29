"""The `br` command line: the only layer that talks to the terminal."""

from typing import Annotated

import typer

from brstudio import __version__
from brstudio.config.settings import Settings, describe, load_settings
from brstudio.errors import BrStudioError, SettingsError
from brstudio.logging import LogFormat, LogLevel, configure_logging

app = typer.Typer(name="br", no_args_is_help=True, add_completion=False)
config_app = typer.Typer(help="Inspect the configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")


def _print_version(value: bool) -> None:
    """Print the package version and exit, for the eager --version option."""
    if value:
        typer.echo(f"br {__version__}")
        raise typer.Exit


@app.callback()
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_print_version, is_eager=True, help="Show the version and exit."
        ),
    ] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Log debug messages (overrides BR_LOG_LEVEL).")
    ] = False,
    log_json: Annotated[
        bool, typer.Option("--log-json", help="Write logs as JSON lines (overrides BR_LOG_FORMAT).")
    ] = False,
) -> None:
    """Beyond Reality Studio: take a documentary from an idea to a published video."""
    try:
        settings = load_settings()
    except SettingsError as error:
        typer.echo(f"br: {error}", err=True)
        raise typer.Exit(code=2) from error
    configure_logging(
        level=LogLevel.DEBUG if verbose else settings.log_level,
        fmt=LogFormat.JSON if log_json else settings.log_format,
    )
    ctx.obj = settings


def _settings(ctx: typer.Context) -> Settings:
    """The settings the root callback loaded for this invocation."""
    settings = ctx.find_root().obj
    if not isinstance(settings, Settings):
        raise BrStudioError("settings were not loaded; commands must run under the br app")
    return settings


@config_app.command("show")
def config_show(ctx: typer.Context) -> None:
    """Print the effective settings as BR_NAME=value lines. Secrets are never settings."""
    for name, value in describe(_settings(ctx)).items():
        typer.echo(f"{name}={value}")
