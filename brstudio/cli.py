"""The `br` command line: the only layer that talks to the terminal."""

from dataclasses import dataclass, field
from typing import Annotated

import typer

from brstudio import __version__
from brstudio.config.settings import Settings, describe, load_settings
from brstudio.errors import BrStudioError, SettingsError
from brstudio.logging import (
    LogFormat,
    LogLevel,
    configure_logging,
    get_logger,
    resolve_log_options,
)

app = typer.Typer(name="br", no_args_is_help=True, add_completion=False)
config_app = typer.Typer(help="Inspect the configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")


@dataclass
class _Invocation:
    """The global options of one `br` run, and the settings once a command asks for them."""

    verbose: bool
    log_json: bool
    settings: Settings | None = field(default=None)

    def load(self) -> Settings:
        """Load settings and configure logging on first use. Bad settings exit 2 with a message."""
        if self.settings is None:
            try:
                self.settings = load_settings()
            except SettingsError as error:
                typer.echo(f"br: {error}", err=True)
                raise typer.Exit(code=2) from error
            level, fmt = resolve_log_options(
                self.settings.log_level,
                self.settings.log_format,
                verbose=self.verbose,
                log_json=self.log_json,
            )
            configure_logging(level, fmt)
            get_logger().debug("settings.loaded", **describe(self.settings))
        return self.settings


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
    # Settings load lazily (see _settings), so `--help` on any command works with a broken config.
    # Until then, log from the flags alone, so logs never land on stdout.
    configure_logging(
        *resolve_log_options(LogLevel.INFO, LogFormat.AUTO, verbose=verbose, log_json=log_json)
    )
    ctx.obj = _Invocation(verbose=verbose, log_json=log_json)


def _settings(ctx: typer.Context) -> Settings:
    """The settings for this run. Every command that needs config calls this first."""
    invocation = ctx.find_root().obj
    if not isinstance(invocation, _Invocation):
        raise BrStudioError("commands must run under the br app")
    return invocation.load()


@config_app.command("show")
def config_show(ctx: typer.Context) -> None:
    """Print the effective settings as BR_NAME=value lines. Secrets are never settings."""
    for name, value in describe(_settings(ctx)).items():
        typer.echo(f"{name}={value}")
