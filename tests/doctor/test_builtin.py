from pathlib import Path

import httpx

from brstudio.config.models import ModelRegistry, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.doctor.base import CheckResult, Status
from brstudio.doctor.builtin import builtin_checks
from brstudio.errors import ModelRegistryError
from tests.fakes.keyring import InMemoryKeyring

AUTH = ["openai auth", "anthropic auth", "elevenlabs auth", "higgsfield auth"]


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(599)))


def _broken() -> ModelRegistry:
    raise ModelRegistryError(Path("models.yaml"), ("models.x.prices: missing",))


def test_builtin_checks_end_with_models_yaml_and_each_vendor_auth_check(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    settings = Settings(library_root=tmp_path, _env_file=None)

    checks = builtin_checks(settings, SecretStore(fake_keyring), _http(), load_models).checks

    assert [c.name for c in checks][-5:] == ["models.yaml", *AUTH]


async def test_builtin_checks_report_a_broken_models_yaml_and_skip_auth(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    settings = Settings(library_root=tmp_path, _env_file=None)
    checks = builtin_checks(settings, SecretStore(fake_keyring), _http(), _broken).checks

    results: list[CheckResult] = [await c.run() for c in checks[-5:]]

    assert [(r.name, r.status) for r in results] == [
        ("models.yaml", Status.FAIL),
        *((name, Status.SKIP) for name in AUTH),
    ]
    assert "models.x.prices: missing" in results[0].detail
