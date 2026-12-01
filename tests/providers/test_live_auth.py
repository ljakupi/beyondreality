"""The doctor's auth checks against the real vendors, with the real keys. Free: nothing is
generated, so nothing is reserved or recorded in the ledger.

Run it with the rest of the live suite (`make smoke-live`) or alone:

    uv run pytest -m live --budget-usd 0.01 tests/providers/test_live_auth.py

It needs every key in the Keychain, the ElevenLabs one with the permissions the adapters use.
The answers are recorded into `tests/cassettes/auth/live/`.
"""

import httpx
import pytest

from brstudio.config.models import load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.doctor.base import Status
from brstudio.providers.auth_checks import auth_checks
from tests.providers.cassettes import recording_vcr

pytestmark = pytest.mark.live

RECORD = recording_vcr("auth", serializer="yaml")  # YAML: the alignment probe uploads bytes


async def test_live_doctor_auth_checks_pass_for_every_vendor(live_secrets: SecretStore) -> None:
    settings = Settings(offline=False, _env_file=None)

    with RECORD.use_cassette("doctor.yaml"):
        async with httpx.AsyncClient() as http:
            results = [
                await check.run()
                for check in auth_checks(settings, live_secrets, http, load_models())
            ]

    report = "\n".join(f"{r.name}: {r.status} {r.detail}" for r in results)
    assert {r.status for r in results} == {Status.OK}, report
