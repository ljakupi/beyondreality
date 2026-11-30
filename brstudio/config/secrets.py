"""API keys in the macOS Keychain (through `keyring`): the only way brstudio reads or stores a key.

Values travel wrapped in `Secret`, which never shows them in `str`, `repr`, f-strings or logs, and
can't be pickled into a cache. Call `reveal()` only at the point a provider sends the key.
"""

from enum import StrEnum
from typing import Final, NoReturn, Self, final

import keyring
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError

from brstudio.errors import MissingSecretError, SecretStoreError
from brstudio.logging import get_logger

SERVICE: Final = "brstudio"
_MASK: Final = "***"


class SecretName(StrEnum):
    """The API keys brstudio keeps, one Keychain entry each under the `brstudio` service."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    ELEVENLABS = "elevenlabs"
    HIGGSFIELD = "higgsfield"


@final
class Secret:
    """A secret value that renders as `***` everywhere; `reveal()` is the only way to read it."""

    __slots__ = ("_value",)
    _value: str

    def __init__(self, value: str) -> None:
        object.__setattr__(self, "_value", value)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("a Secret is read-only")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("a Secret is read-only")

    def reveal(self) -> str:
        """The value itself, for the one call that sends it (an HTTP header). Never log it."""
        return self._value

    def __repr__(self) -> str:
        return f"Secret({_MASK!r})"

    def __str__(self) -> str:
        return _MASK

    def __format__(self, format_spec: str) -> str:
        return format(_MASK, format_spec)

    def __copy__(self) -> Self:
        return self  # read-only, so a copy can be the same object

    def __deepcopy__(self, memo: object) -> Self:
        return self

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("a Secret can't be pickled, so it never lands in a cache or on disk")


class SecretStore:
    """Reads and stores API keys through a keyring backend (the macOS Keychain outside tests)."""

    def __init__(self, backend: KeyringBackend, service: str = SERVICE) -> None:
        self._backend = backend
        self._service = service

    @classmethod
    def from_keychain(cls) -> Self:
        """A store on keyring's active backend: the macOS Keychain, or the test fake."""
        return cls(keyring.get_keyring())

    def get(self, name: SecretName) -> Secret | None:
        """The key, or None when it isn't stored."""
        try:
            value = self._backend.get_password(self._service, name.value)
        except KeyringError as error:
            raise SecretStoreError(
                f"couldn't read the {name} key from the Keychain: {error}"
            ) from error
        return None if value is None else Secret(value)

    def has(self, name: SecretName) -> bool:
        """Whether the key is stored."""
        return self.get(name) is not None

    def require(self, name: SecretName) -> Secret:
        """The key, or MissingSecretError naming the `br secrets set` command that fixes it."""
        secret = self.get(name)
        if secret is None:
            raise MissingSecretError(name.value)
        return secret

    def store(self, name: SecretName, secret: Secret) -> bool:
        """Store the key; True if it replaced an earlier value. Logs the name only."""
        replaced = self.has(name)
        try:
            self._backend.set_password(self._service, name.value, secret.reveal())
        except KeyringError as error:
            raise SecretStoreError(
                f"couldn't store the {name} key in the Keychain: {error}"
            ) from error
        get_logger().debug("secret.stored", name=name.value, replaced=replaced)
        return replaced

    def status(self) -> dict[SecretName, bool]:
        """Every SecretName mapped to whether it's stored. Never includes a value."""
        return {name: self.has(name) for name in SecretName}
