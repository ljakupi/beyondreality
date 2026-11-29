import json

import pytest
import typer
from typer.testing import CliRunner

from brstudio import __version__
from brstudio.cli import app, main
from brstudio.config.settings import Settings
from brstudio.logging import get_logger

runner = CliRunner()


pytestmark = pytest.mark.usefixtures("isolated_config")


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


@pytest.mark.parametrize("args", [["--help"], ["config", "--help"], ["config", "show", "--help"]])
def test_cli_help_works_with_invalid_settings(args: list[str]) -> None:
    result = runner.invoke(app, args, env={"BR_LOG_LEVEL": "LOUD"})

    assert result.exit_code == 0


def test_cli_verbose_writes_debug_logs_to_stderr() -> None:
    result = runner.invoke(app, ["-v", "--log-json", "config", "show"])

    events = [json.loads(line) for line in result.stderr.splitlines()]
    assert {"event": "settings.loaded", "level": "debug"}.items() <= events[0].items()


def test_cli_without_verbose_hides_debug_logs() -> None:
    result = runner.invoke(app, ["--log-json", "config", "show"])

    assert result.stderr == ""


def test_cli_config_show_prints_every_setting() -> None:
    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 0
    shown = {line.split("=", 1)[0] for line in result.stdout.splitlines()}
    assert shown == {f"BR_{name.upper()}" for name in Settings.model_fields}


def test_cli_config_show_reflects_env_override() -> None:
    result = runner.invoke(app, ["config", "show"], env={"BR_OFFLINE": "1"})

    assert "BR_OFFLINE=true" in result.stdout.splitlines()


def test_cli_config_show_masks_database_password() -> None:
    url = "postgresql+psycopg://brstudio:hunter2@localhost:5432/brstudio"

    result = runner.invoke(app, ["config", "show"], env={"BR_DATABASE_URL": url})

    assert "hunter2" not in result.output


def test_cli_invalid_setting_exits_2_with_message() -> None:
    result = runner.invoke(app, ["config", "show"], env={"BR_LOG_LEVEL": "LOUD"})

    assert result.exit_code == 2
    assert "BR_LOG_LEVEL" in result.stderr
    assert "Traceback" not in result.output


@pytest.mark.parametrize("flags", [["--verbose"], ["-v"], ["--log-json"], ["-v", "--log-json"]])
def test_cli_global_logging_flags_are_accepted(flags: list[str]) -> None:
    result = runner.invoke(app, [*flags, "config", "show"])

    assert result.exit_code == 0


@pytest.mark.parametrize("log_json", [False, True])
def test_cli_callback_sends_logs_to_stderr_before_settings_load(
    capsys: pytest.CaptureFixture[str], log_json: bool
) -> None:
    ctx = typer.Context(typer.main.get_command(app))

    main(ctx, verbose=False, log_json=log_json)
    get_logger().info("early.event")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "early.event" in captured.err
