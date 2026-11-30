"""Typed errors raised by brstudio. Every app error derives from BrStudioError."""

from decimal import Decimal
from pathlib import Path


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


class BudgetError(BrStudioError):
    """A paid call was refused because of its production's budget (red line 5)."""

    def __init__(
        self,
        message: str,
        *,
        production_id: int,
        budget_usd: Decimal,
        spent_usd: Decimal,
        estimate_usd: Decimal,
    ) -> None:
        super().__init__(message)
        self.production_id = production_id
        self.budget_usd = budget_usd
        self.spent_usd = spent_usd
        self.estimate_usd = estimate_usd


class BudgetPausedError(BudgetError):
    """Spending reached the pause threshold (90%), so the production pauses and escalates."""


class BudgetExceededError(BudgetError):
    """The call's estimated cost would take the production over its budget."""


class YamlFileError(BrStudioError):
    """A hand-edited YAML config file can't be read or parsed; `problem` says what and where."""

    def __init__(self, path: Path, problem: str) -> None:
        super().__init__(f"{path}: {problem}")
        self.path = path
        self.problem = problem


class BrandBibleError(BrStudioError):
    """The brand bible can't be read or isn't valid; `problems` lists each one as `where: what`."""

    def __init__(self, path: Path, problems: tuple[str, ...]) -> None:
        super().__init__(f"{path} is not a valid brand bible")
        self.path = path
        self.problems = problems


class UnknownModelError(BrStudioError):
    """Code asked the model registry for a key that `models.yaml` doesn't define."""

    def __init__(self, key: str, known: tuple[str, ...]) -> None:
        listed = ", ".join(known) or "none yet"
        super().__init__(f"No model {key!r} in models.yaml. Known: {listed}")
        self.key = key
        self.known = known


class ModelRegistryError(BrStudioError):
    """`models.yaml` can't be read or isn't valid; `problems` lists each one as `where: what`."""

    def __init__(self, path: Path, problems: tuple[str, ...]) -> None:
        super().__init__(f"{path} is not a valid model registry: {'; '.join(problems)}")
        self.path = path
        self.problems = problems


class CacheError(BrStudioError):
    """The provider cache was given a bad key or holds an entry that is corrupt or was changed."""
