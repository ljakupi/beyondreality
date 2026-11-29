from collections.abc import Iterator
from pathlib import Path

import pytest
import structlog
from typer.testing import CliRunner

from brstudio import __version__
from brstudio.cli import app
from brstudio.config.settings import Settings

runner = CliRunner()


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Run each command without CI's BR_* variables or a real .env, and undo its logging setup."""
    for name in Settings.model_fields:
        monkeypatch.delenv(f"BR_{name.upper()}", raising=False)
    monkeypatch.chdir(tmp_path)
    yield
    structlog.reset_defaults()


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


def test_cli_help_works_with_invalid_settings() -> None:
    result = runner.invoke(app, ["--help"], env={"BR_LOG_LEVEL": "LOUD"})

    assert result.exit_code == 0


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
