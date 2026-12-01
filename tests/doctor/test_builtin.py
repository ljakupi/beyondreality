from pathlib import Path

import httpx

from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.doctor.builtin import builtin_checks
from tests.fakes.keyring import InMemoryKeyring


def test_builtin_checks_end_with_each_vendor_auth_check(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    settings = Settings(library_root=tmp_path, _env_file=None)
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(599)))

    names = [c.name for c in builtin_checks(settings, SecretStore(fake_keyring), http).checks]

    assert names[-4:] == ["openai auth", "anthropic auth", "elevenlabs auth", "higgsfield auth"]
