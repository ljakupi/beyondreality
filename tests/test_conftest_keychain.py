import keyring
import pytest
from keyring.backends import fail

from tests.fakes.keyring import InMemoryKeyring, require_fake_keyring


def test_conftest_installs_the_in_memory_keyring() -> None:
    assert type(keyring.get_keyring()) is InMemoryKeyring


def test_conftest_gives_each_test_an_empty_keyring(fake_keyring: InMemoryKeyring) -> None:
    assert fake_keyring.passwords == {}


def test_conftest_fixture_is_the_active_backend(fake_keyring: InMemoryKeyring) -> None:
    assert keyring.get_keyring() is fake_keyring


def test_require_fake_keyring_fails_for_a_real_backend() -> None:
    with pytest.raises(pytest.fail.Exception, match="must never touch the real Keychain"):
        require_fake_keyring(fail.Keyring())


def test_in_memory_keyring_is_never_auto_detected() -> None:
    assert InMemoryKeyring not in set(InMemoryKeyring.get_viable_backends())
