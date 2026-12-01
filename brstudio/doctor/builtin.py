"""The checks `br doctor` runs by default, ending with each vendor's auth check."""

from collections.abc import Callable

import httpx

from brstudio.config.models import ModelRegistry, load_models
from brstudio.config.secrets import SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.doctor.base import Check, CheckRegistry, CheckResult, FixedCheck, Status
from brstudio.doctor.database import MigrationsCheck, PostgresCheck
from brstudio.doctor.keys import key_checks
from brstudio.doctor.system import (
    DiskSpaceCheck,
    EncoderCheck,
    LibraryRootCheck,
    PythonCheck,
    ToolCheck,
)
from brstudio.errors import ModelRegistryError
from brstudio.providers.auth_checks import auth_checks


def builtin_checks(
    settings: Settings,
    store: SecretStore,
    http: httpx.AsyncClient,
    load: Callable[[], ModelRegistry] = load_models,
) -> CheckRegistry:
    """Python, FFmpeg, encoders, Postgres, migrations, keys, library, disk, models.yaml, then
    each vendor's auth check.

    The auth checks send their requests on `http`, which the caller closes.
    """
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
            *_vendor_checks(settings, store, http, load),
        ]
    )


def _vendor_checks(
    settings: Settings,
    store: SecretStore,
    http: httpx.AsyncClient,
    load: Callable[[], ModelRegistry],
) -> list[Check]:
    """A models.yaml row, then the auth checks; skipped, not crashed, when models.yaml is bad."""
    try:
        models = load()
    except ModelRegistryError as error:
        broken = CheckResult(
            "models.yaml",
            Status.FAIL,
            str(error),
            "Fix each problem in brstudio/config/models.yaml.",
        )
        skipped = [
            CheckResult(f"{name.value} auth", Status.SKIP, "models.yaml couldn't be read")
            for name in SecretName
        ]
        return [FixedCheck(broken), *(FixedCheck(result) for result in skipped)]
    count = len(models.keys())
    loaded = CheckResult("models.yaml", Status.OK, f"{count} model{'s' * (count != 1)}")
    return [FixedCheck(loaded), *auth_checks(settings, store, http, models)]
