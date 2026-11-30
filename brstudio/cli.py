"""The `br` command line: the only layer that talks to the terminal."""

from dataclasses import dataclass, field
from typing import Annotated

import keyring
import typer

from brstudio import __version__
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings, describe, load_settings
from brstudio.errors import BrStudioError, SecretStoreError, SettingsError
from brstudio.logging import (
    LogFormat,
    LogLevel,
    configure_logging,
    get_logger,
    resolve_log_options,
)

# Crash output never shows local variables: a frame's locals can hold an API key.
app = typer.Typer(
    name="br", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False
)
config_app = typer.Typer(help="Inspect the configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")
secrets_app = typer.Typer(
    help="Store API keys in the macOS Keychain and check which are set.", no_args_is_help=True
)
app.add_typer(secrets_app, name="secrets")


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


def _secret_store() -> SecretStore:
    """The Keychain, through keyring's active backend (tests install an in-memory one)."""
    return SecretStore(keyring.get_keyring())


def _keychain_failed(error: SecretStoreError) -> typer.Exit:
    """Report a Keychain failure on stderr; the caller raises the returned exit (code 1)."""
    typer.echo(f"br: {error}", err=True)
    return typer.Exit(code=1)


@secrets_app.command("status")
def secrets_status() -> None:
    """Print each API key as present or missing. Never prints a value."""
    try:
        status = _secret_store().status()
    except SecretStoreError as error:
        raise _keychain_failed(error) from error
    for name, present in status.items():
        typer.echo(f"{name}: {'present' if present else 'missing'}")


@secrets_app.command("set")
def secrets_set(
    name: Annotated[SecretName, typer.Argument(help="Which API key to store.")],
) -> None:
    """Store an API key in the Keychain. The prompt hides what you type or paste."""
    value: str = typer.prompt(f"{name} API key", hide_input=True).strip()
    if not value:
        typer.echo("br: the key is empty, so nothing was stored.", err=True)
        raise typer.Exit(code=1)
    try:
        replaced = _secret_store().store(name, Secret(value))
    except SecretStoreError as error:
        raise _keychain_failed(error) from error
    typer.echo(f"{'Replaced' if replaced else 'Stored'} the {name} key in the Keychain.")
