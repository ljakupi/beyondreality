"""Typed settings: the only module that reads the environment or `.env`.

Secrets never go here; they live in the Keychain.
"""

import os
import re
from pathlib import Path

from dotenv import dotenv_values
from pydantic import Field, PostgresDsn, ValidationError, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from brstudio.errors import SettingsError
from brstudio.logging import LogFormat, LogLevel

ENV_PREFIX = "BR_"
DEFAULT_ENV_FILE = Path(".env")
_URL_PASSWORD = re.compile(r"(?<=://)([^:/@]*):[^@/]*@")


class Settings(BaseSettings):
    """Every non-secret setting: `BR_*` environment variables win over `.env`, then defaults."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore", frozen=True)

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql+psycopg://localhost:5432/brstudio"),
        description="PostgreSQL URL (psycopg 3 driver).",
    )
    library_root: Path = Field(default=Path("library"), description="Where generated media goes.")
    offline: bool = Field(default=False, description="Use fake providers; never call a paid API.")
    log_level: LogLevel = Field(default=LogLevel.INFO, description="Lowest level that is logged.")
    log_format: LogFormat = Field(
        default=LogFormat.AUTO,
        description="auto (console on a terminal, else JSON), console, json.",
    )
    min_free_disk_gb: float = Field(
        default=20.0, gt=0, description="br doctor warns below this much free disk, in GB."
    )

    @field_validator("log_level", "log_format", mode="before")
    @classmethod
    def _case_insensitive(cls, value: object, info: ValidationInfo) -> object:
        """Accept `debug` for `DEBUG` and `JSON` for `json`."""
        if not isinstance(value, str):
            return value
        return value.upper() if info.field_name == "log_level" else value.lower()


def env_name(field: str) -> str:
    """The environment variable that sets a field, e.g. `log_level` -> `BR_LOG_LEVEL`."""
    return f"{ENV_PREFIX}{field.upper()}"


def load_settings(env_file: Path | None = DEFAULT_ENV_FILE) -> Settings:
    """Load and validate settings, raising SettingsError that names every bad or unknown setting."""
    unknown = _unknown_names(env_file)
    if unknown:
        raise SettingsError(f"unknown setting(s) {', '.join(unknown)}; see .env.example")
    try:
        return Settings(_env_file=env_file)
    except ValidationError as error:
        problems = "; ".join(
            f"{env_name(str(err['loc'][0])) if err['loc'] else 'settings'}: {err['msg']}"
            for err in error.errors()
        )
        raise SettingsError(f"invalid settings: {problems}") from error


def _unknown_names(env_file: Path | None) -> list[str]:
    """`BR_*` names in the environment or `.env` that match no setting (usually a typo)."""
    known = {env_name(field) for field in Settings.model_fields}
    names = set(os.environ)
    if env_file is not None and env_file.is_file():
        names |= set(dotenv_values(env_file))
    return sorted(n for n in names if n.upper().startswith(ENV_PREFIX) and n.upper() not in known)


def describe(settings: Settings) -> dict[str, str]:
    """The effective settings as `BR_NAME -> value`, with any password in a URL masked."""
    shown: dict[str, str] = {}
    for field, value in settings.model_dump(mode="json").items():
        text = str(value).lower() if isinstance(value, bool) else str(value)
        shown[env_name(field)] = _URL_PASSWORD.sub(r"\1:***@", text)
    return shown
