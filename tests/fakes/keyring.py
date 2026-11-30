"""An in-memory keyring backend, so no test ever reads or writes the real macOS Keychain."""

import pytest
from keyring.backend import KeyringBackend
from keyring.backends import fail
from keyring.compat import properties
from keyring.errors import PasswordDeleteError


class InMemoryKeyring(KeyringBackend):
    """Keeps passwords in a dict for one test. Installed explicitly by tests/conftest.py."""

    def __init__(self) -> None:
        super().__init__()  # type: ignore[no-untyped-call]  # keyring's __init__ isn't annotated
        self.passwords: dict[tuple[str, str], str] = {}

    @properties.classproperty
    def priority(self) -> float:  # keyring's classproperty passes the class
        # Not viable for keyring's auto-detection: only a test can install this backend.
        raise RuntimeError("InMemoryKeyring is for tests and must be installed explicitly")

    def get_password(self, service: str, username: str) -> str | None:
        return self.passwords.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.passwords[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.passwords.pop((service, username), None) is None:
            raise PasswordDeleteError(f"no password for {username!r} in {service!r}")


def unavailable_keyring() -> KeyringBackend:
    """keyring's `fail` backend: a real (non-fake) backend that raises on every call, on any OS."""
    return fail.Keyring()  # type: ignore[no-untyped-call]  # keyring's __init__ isn't annotated


def _qualified_name(backend: KeyringBackend) -> str:
    return f"{type(backend).__module__}.{type(backend).__qualname__}"


def require_fake_keyring(backend: KeyringBackend) -> InMemoryKeyring:
    """Fail the test unless `backend` is the in-memory fake: no test may reach a real keychain."""
    if type(backend) is not InMemoryKeyring:
        pytest.fail(
            f"the active keyring backend is {_qualified_name(backend)}, not the in-memory fake. "
            "Tests must never touch the real Keychain.",
            pytrace=False,
        )
    return backend
