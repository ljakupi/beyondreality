"""Key checks: each API key in the Keychain, reported as present or missing, never by value."""

from dataclasses import dataclass

from brstudio.config.secrets import SecretName, SecretStore
from brstudio.doctor.base import CheckResult, Status
from brstudio.errors import SecretStoreError


@dataclass(frozen=True, slots=True)
class KeyCheck:
    """One API key is stored. Missing is a warning: only stages that use that vendor need it."""

    secret: SecretName
    store: SecretStore

    @property
    def name(self) -> str:
        return f"{self.secret} key"

    async def run(self) -> CheckResult:
        """OK if stored, WARN if missing, FAIL if the Keychain can't be read."""
        try:
            present = self.store.has(self.secret)
        except SecretStoreError as error:
            return CheckResult(self.name, Status.FAIL, str(error), "Unlock the login Keychain.")
        if present:
            return CheckResult(self.name, Status.OK, "present")
        return CheckResult(
            self.name, Status.WARN, "missing", f"uv run br secrets set {self.secret}"
        )


def key_checks(store: SecretStore) -> list[KeyCheck]:
    """A check for every SecretName, in enum order."""
    return [KeyCheck(name, store) for name in SecretName]
