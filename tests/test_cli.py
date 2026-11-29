from typer.testing import CliRunner

from brstudio import __version__
from brstudio.cli import app

runner = CliRunner()


def test_cli_help_exits_zero() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "Usage" in result.output


def test_cli_version_prints_package_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == f"br {__version__}"


def test_cli_without_arguments_shows_help() -> None:
    result = runner.invoke(app, [])

    assert "Usage" in result.output


def test_cli_without_arguments_exits_with_usage_error() -> None:
    result = runner.invoke(app, [])

    assert result.exit_code == 2  # click's no_args_is_help: help, then a usage-error exit
