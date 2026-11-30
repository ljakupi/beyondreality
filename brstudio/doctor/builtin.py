"""The checks `br doctor` runs by default. Providers add their own auth checks in M2 (#21)."""

from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.doctor.base import CheckRegistry
from brstudio.doctor.database import MigrationsCheck, PostgresCheck
from brstudio.doctor.keys import key_checks
from brstudio.doctor.system import (
    DiskSpaceCheck,
    EncoderCheck,
    LibraryRootCheck,
    PythonCheck,
    ToolCheck,
)


def builtin_checks(settings: Settings, store: SecretStore) -> CheckRegistry:
    """Python, FFmpeg tools and encoders, Postgres and migrations, every key, library and disk."""
    database_url = str(settings.database_url)
    return CheckRegistry(
        [
            PythonCheck(),
            ToolCheck("ffmpeg"),
            ToolCheck("ffprobe"),
            EncoderCheck(),
            PostgresCheck(database_url),
            MigrationsCheck(database_url),
            *key_checks(store),
            LibraryRootCheck(settings.library_root),
            DiskSpaceCheck(settings.library_root, settings.min_free_disk_gb),
        ]
    )
