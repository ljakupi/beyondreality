from pathlib import Path

import pytest

from tests.fakes.keyring import InMemoryKeyring
from tests.providers.elevenlabs.harness import Harness


@pytest.fixture
def harness(tmp_path: Path, fake_keyring: InMemoryKeyring) -> Harness:
    return Harness(tmp_path, fake_keyring)
