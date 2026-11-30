"""Typed errors raised by brstudio. Every app error derives from BrStudioError."""


class BrStudioError(Exception):
    """Base class for every error brstudio raises, so callers can catch the app's errors as one."""


class SettingsError(BrStudioError):
    """The configuration (environment or .env) is invalid; the message names each bad setting."""


class MissingSecretError(BrStudioError):
    """A needed API key isn't in the Keychain; the message names the command that stores it."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"No {name} API key in the Keychain. Store it with: uv run br secrets set {name}"
        )
        self.name = name


class SecretStoreError(BrStudioError):
    """The Keychain couldn't be read or written (locked, denied or unavailable)."""
