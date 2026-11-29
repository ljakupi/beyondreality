"""Typed errors raised by brstudio. Every app error derives from BrStudioError."""


class BrStudioError(Exception):
    """Base class for every error brstudio raises, so callers can catch the app's errors as one."""


class SettingsError(BrStudioError):
    """The configuration (environment or .env) is invalid; the message names each bad setting."""
