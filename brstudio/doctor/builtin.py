"""The checks `br doctor` runs by default, ending with each vendor's auth check."""

import httpx

from brstudio.config.models import ModelRegistry, load_models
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
from brstudio.providers.auth_checks import auth_checks


def builtin_checks(
    settings: Settings,
    store: SecretStore,
    http: httpx.AsyncClient,
    registry: ModelRegistry | None = None,
) -> CheckRegistry:
    """Python, FFmpeg, encoders, Postgres, migrations, keys, library, disk, then vendor auth.

    The auth checks send their requests on `http`, which the caller closes.
    """
    database_url = str(settings.database_url)
    models = registry if registry is not None else load_models()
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
            *auth_checks(settings, store, http, models),
        ]
    )
