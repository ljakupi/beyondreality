"""Typed settings: the only module that reads the environment or `.env`.

Secrets never go here; they live in the Keychain.
"""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import dotenv_values
from pydantic import Field, PostgresDsn, ValidationError, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from brstudio.errors import SettingsError
from brstudio.logging import LogFormat, LogLevel

ENV_PREFIX = "BR_"
DEFAULT_ENV_FILE = Path(".env")
_MASK = "***"
_QUERY_PASSWORD = re.compile(r"(?i)(^|&)(password=)[^&]*")


class Settings(BaseSettings):
    """Every non-secret setting: `BR_*` environment variables win over `.env`, then defaults."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore", frozen=True)

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql+psycopg://localhost:5432/brstudio"),
        # May carry a password: the one exception to Keychain-only secrets (ADR 0005).
        # Never log it unmasked; use mask_url_password().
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
    problems = [f"{name}: unknown setting, see .env.example" for name in _unknown_names(env_file)]
    try:
        settings = Settings(_env_file=env_file)
    except ValidationError as error:
        problems += [
            f"{env_name(str(err['loc'][0])) if err['loc'] else 'settings'}: {err['msg']}"
            for err in error.errors()
        ]
        raise SettingsError(f"invalid settings: {'; '.join(problems)}") from error
    if problems:
        raise SettingsError(f"invalid settings: {'; '.join(problems)}")
    return settings


def _unknown_names(env_file: Path | None) -> list[str]:
    """`BR_*` names in the environment or `.env` that match no setting (usually a typo)."""
    known = {env_name(field) for field in Settings.model_fields}
    names = set(os.environ)
    if env_file is not None and env_file.is_file():
        names |= set(dotenv_values(env_file))
    return sorted(n for n in names if n.upper().startswith(ENV_PREFIX) and n.upper() not in known)


def mask_url_password(url: str) -> str:
    """The URL with any password, in the userinfo or a `password=` query parameter, replaced."""
    parts = urlsplit(url)
    userinfo, at, hosts = parts.netloc.rpartition("@")
    netloc = (
        f"{userinfo.split(':', 1)[0]}:{_MASK}@{hosts}" if at and ":" in userinfo else parts.netloc
    )
    # Only the password value changes; the rest of the query is shown exactly as given.
    query = _QUERY_PASSWORD.sub(rf"\1\2{_MASK}", parts.query)
    return urlunsplit(parts._replace(netloc=netloc, query=query))


def describe(settings: Settings) -> dict[str, str]:
    """The effective settings as `BR_NAME -> value`, with the database password masked."""
    shown: dict[str, str] = {}
    for field, value in settings.model_dump(mode="json").items():
        shown[env_name(field)] = str(value).lower() if isinstance(value, bool) else str(value)
    shown[env_name("database_url")] = mask_url_password(str(settings.database_url))
    return shown
