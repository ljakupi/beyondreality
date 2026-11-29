import re
from pathlib import Path

import pytest
from pydantic import SecretBytes, SecretStr

from brstudio.config.settings import Settings, describe, load_settings
from brstudio.errors import SettingsError
from brstudio.logging import LogFormat, LogLevel

pytestmark = pytest.mark.usefixtures("isolated_config")


def test_load_settings_defaults_without_env_file() -> None:
    settings = load_settings(env_file=None)

    assert settings.log_level is LogLevel.INFO
    assert settings.log_format is LogFormat.AUTO
    assert settings.offline is False


def test_load_settings_env_var_overrides_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BR_LOG_LEVEL", "debug")

    settings = load_settings(env_file=None)

    assert settings.log_level is LogLevel.DEBUG


def test_load_settings_reads_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("BR_OFFLINE=1\nBR_LIBRARY_ROOT=/data/library\n")

    settings = load_settings(env_file=env_file)

    assert settings.offline is True
    assert settings.library_root == Path("/data/library")


def test_load_settings_reads_dot_env_in_working_directory(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("BR_MIN_FREE_DISK_GB=5\n")

    settings = load_settings()

    assert settings.min_free_disk_gb == 5


def test_load_settings_env_var_beats_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("BR_LOG_FORMAT=console\n")
    monkeypatch.setenv("BR_LOG_FORMAT", "json")

    settings = load_settings(env_file=env_file)

    assert settings.log_format is LogFormat.JSON


def test_load_settings_ignores_other_tools_keys_in_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("OTHER_TOOL_SETTING=x\n")

    settings = load_settings(env_file=env_file)

    assert settings.offline is False


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("BR_LOG_LEVEL", "LOUD"),
        ("BR_LOG_FORMAT", "xml"),
        ("BR_MIN_FREE_DISK_GB", "-1"),
        ("BR_OFFLINE", "sometimes"),
        ("BR_DATABASE_URL", "mysql://localhost/brstudio"),
    ],
)
def test_load_settings_invalid_value_raises_settings_error(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(SettingsError, match=name):
        load_settings(env_file=None)


def test_load_settings_unknown_key_in_env_file_raises(tmp_path: Path) -> None:
    env_file = tmp_path / "custom.env"
    env_file.write_text("BR_OFLINE=1\n")

    with pytest.raises(SettingsError, match="BR_OFLINE"):
        load_settings(env_file=env_file)


def test_load_settings_unknown_env_var_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BR_LOGLEVEL", "debug")

    with pytest.raises(SettingsError, match="BR_LOGLEVEL"):
        load_settings(env_file=None)


@pytest.mark.parametrize("name", sorted(Settings.model_fields))
def test_settings_field_name_is_not_a_secret(name: str) -> None:
    assert not re.search(r"key|token|secret|password|credential", name)


@pytest.mark.parametrize("name", sorted(Settings.model_fields))
def test_settings_field_type_is_not_a_secret(name: str) -> None:
    annotation = Settings.model_fields[name].annotation

    assert annotation not in (SecretStr, SecretBytes)


@pytest.mark.parametrize(
    ("url", "shown_url"),
    [
        (
            "postgresql+psycopg://brstudio:hunter2@db:5432/brstudio",
            "postgresql+psycopg://brstudio:***@db:5432/brstudio",
        ),
        (
            "postgresql+psycopg://brstudio@db:5432/brstudio?password=hunter2&sslmode=require",
            "postgresql+psycopg://brstudio@db:5432/brstudio?password=***&sslmode=require",
        ),
        (
            "postgresql+psycopg://brstudio:hunter2@db1:5432,db2:5433/brstudio",
            "postgresql+psycopg://brstudio:***@db1:5432,db2:5433/brstudio",
        ),
        (
            "postgresql+psycopg://u@db/brstudio?options=-c%20search_path%3Dx&PASSWORD=hunter2",
            "postgresql+psycopg://u@db/brstudio?options=-c%20search_path%3Dx&PASSWORD=***",
        ),
        (
            "postgresql+psycopg://localhost:5432/brstudio",
            "postgresql+psycopg://localhost:5432/brstudio",
        ),
    ],
)
def test_describe_masks_database_password(
    monkeypatch: pytest.MonkeyPatch, url: str, shown_url: str
) -> None:
    monkeypatch.setenv("BR_DATABASE_URL", url)

    shown = describe(load_settings(env_file=None))

    assert shown["BR_DATABASE_URL"] == shown_url


def test_load_settings_reports_unknown_and_invalid_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BR_OFLINE", "1")
    monkeypatch.setenv("BR_LOG_LEVEL", "LOUD")

    with pytest.raises(SettingsError, match=r"BR_OFLINE.*BR_LOG_LEVEL"):
        load_settings(env_file=None)


def test_describe_lists_every_setting() -> None:
    shown = describe(load_settings(env_file=None))

    assert set(shown) == {f"BR_{name.upper()}" for name in Settings.model_fields}


def test_env_example_documents_every_setting() -> None:
    example = (Path(__file__).parents[2] / ".env.example").read_text()

    documented = set(re.findall(r"^#?\s*(BR_[A-Z_]+)=", example, flags=re.MULTILINE))

    assert documented == {f"BR_{name.upper()}" for name in Settings.model_fields}
