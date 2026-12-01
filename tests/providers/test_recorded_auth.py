"""The doctor's auth checks, replayed offline against the real answers `make smoke-live` recorded.

Recorded 2026-12-01 with working keys; the ElevenLabs key had no User permission. The Higgsfield
probe runs on the image model it was recorded with, which models.yaml may no longer name.
"""

import httpx

from brstudio.config.models import load_models
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.doctor.base import CheckResult, Status
from brstudio.providers.auth_checks import auth_checks
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.cassettes import CASSETTES, live_cassette_vcr
from tests.providers.higgsfield.recorded import recorded_registry

REPLAY = live_cassette_vcr("auth", serializer="yaml")
RECORDING = CASSETTES / "auth" / "live" / "doctor.yaml"
KEYS = {
    SecretName.OPENAI: "sk-test-not-a-real-key",
    SecretName.ANTHROPIC: "sk-ant-test-not-a-real-key",
    SecretName.ELEVENLABS: "el-test-not-a-real-key",
    SecretName.HIGGSFIELD: "hf-test-id:hf-test-secret",
}


async def _replayed(keyring: InMemoryKeyring) -> dict[str, CheckResult]:
    secrets = SecretStore(keyring)
    for name, value in KEYS.items():
        secrets.store(name, Secret(value))
    settings = Settings(offline=False, _env_file=None)
    with REPLAY.use_cassette("doctor.yaml"):
        async with httpx.AsyncClient() as http:
            registry = recorded_registry(load_models(), RECORDING)
            checks = auth_checks(settings, secrets, http, registry, FakeClock())
            return {check.name: await check.run() for check in checks}


async def test_recorded_auth_checks_all_pass(fake_keyring: InMemoryKeyring) -> None:
    results = await _replayed(fake_keyring)

    assert {name: r.status for name, r in results.items()} == {
        "openai auth": Status.OK,
        "anthropic auth": Status.OK,
        "elevenlabs auth": Status.OK,
        "higgsfield auth": Status.OK,
    }


async def test_recorded_elevenlabs_answers_read_as_every_permission_held(
    fake_keyring: InMemoryKeyring,
) -> None:
    detail = (await _replayed(fake_keyring))["elevenlabs auth"].detail

    assert detail == (
        "key works; Text to Speech, Forced Alignment, Music and Sound Effects allowed; "
        "plan usage hidden (no User permission)"
    )


async def test_recorded_higgsfield_answer_reads_the_quote(fake_keyring: InMemoryKeyring) -> None:
    detail = (await _replayed(fake_keyring))["higgsfield auth"].detail

    assert detail == "key works; a 1280x720 still quotes $0.004"
