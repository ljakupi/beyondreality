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


class MalformedSecretError(BrStudioError):
    """A stored API key isn't in the form its provider needs. The message says which form and
    the command that replaces it; it never includes the value."""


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


class GatesConfigError(BrStudioError):
    """`gates.yaml` can't be read, isn't valid, or has no entry for a stage that needs one."""


class StageInputError(BrStudioError):
    """A stage needs an upstream artifact the run hasn't produced (a wiring bug in the pipeline)."""


class StageOutputError(BrStudioError):
    """A stage couldn't build a valid artifact from what its model returned (a retry's splice)."""


class RetakeRefusedError(BrStudioError):
    """`br retake` can't redo these stills: no such production or shot, later stages already
    built on the old stills, or an edited prompt the storyboard's checks refuse."""


class StageGateError(BrStudioError):
    """A stage's gate failed, or can't be passed automatically; `feedback` says why."""

    def __init__(self, stage: str, feedback: tuple[str, ...], *, escalate: bool) -> None:
        notes = "; ".join(feedback)
        super().__init__(f"the {stage} stage didn't pass its gate: {notes}")
        self.stage = stage
        self.feedback = feedback
        self.escalate = escalate


class EditPlanError(BrStudioError):
    """Gate 10 found an edit plan its editor can't use. It's a bug, so it stops the run."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__(f"the edit plan is broken (a bug): {'; '.join(problems)}")
        self.problems = problems


class PromptError(BrStudioError):
    """A prompt template can't be found, its front matter is wrong, or it was given bad inputs."""


class CacheError(BrStudioError):
    """The provider cache was given a bad key or holds an entry that is corrupt or was changed."""


class ProviderError(BrStudioError):
    """A provider call failed.

    `retryable`: trying the same request again could succeed (429, 5xx, no response).
    `rejected`: the provider answered with an error status, so it did no paid work and the
    ledger records $0. Otherwise the provider may have charged, and the ledger keeps the
    estimate unless `cost_usd` says what it reported.
    `retry_after_s`: how long the provider asked us to wait (its Retry-After), if it said.
    """

    retryable: bool = False
    rejected: bool = False

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = None,
        cost_usd: Decimal | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.cost_usd = cost_usd
        self.retry_after_s = retry_after_s


class ProviderRequestError(ProviderError):
    """The provider refused the request (a 4xx other than 429); sending it again won't help.

    `body` is the start of the provider's answer, so a caller can tell its error codes apart.
    """

    rejected = True

    def __init__(
        self, message: str, *, provider: str, status_code: int | None = None, body: str = ""
    ) -> None:
        super().__init__(message, provider=provider, status_code=status_code)
        self.body = body


class ProviderRateLimitedError(ProviderError):
    """429: too many requests."""

    retryable = True
    rejected = True

    def __init__(self, message: str, *, provider: str, retry_after_s: float | None = None) -> None:
        super().__init__(message, provider=provider, status_code=429, retry_after_s=retry_after_s)


class ProviderServerError(ProviderError):
    """The provider failed on its side (5xx)."""

    retryable = True
    rejected = True


class ProviderTimeoutError(ProviderError):
    """No response: the request timed out or the connection failed. It may have been charged."""

    retryable = True


class ProviderPollTimeoutError(ProviderTimeoutError):
    """An async job wasn't done by the poll deadline. It stays recorded, so it can be resumed."""

    retryable = False

    def __init__(self, message: str, *, provider: str, job_id: str) -> None:
        super().__init__(message, provider=provider)
        self.job_id = job_id


class ProviderJobFailedError(ProviderError):
    """An async job finished without a usable result. `cost_usd` is what the provider reported,
    if any. `charged=False` says the provider bills nothing for such an end (its docs say so,
    though no cost was reported), so the ledger records $0 as an estimate."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        job_id: str,
        cost_usd: Decimal | None = None,
        charged: bool = True,
    ) -> None:
        super().__init__(message, provider=provider, cost_usd=cost_usd)
        self.job_id = job_id
        self.rejected = not charged


class ProviderResponseError(ProviderError):
    """The provider answered with success, but the response isn't what the adapter expects."""


class UnusableModelError(BrStudioError):
    """A registry entry can't serve the call asked of it: another provider's model, or a price
    the call needs is missing from `models.yaml`."""


class UnsupportedSchemaError(BrStudioError):
    """A model's JSON Schema uses something a provider's structured output can't express
    (such as a free-form mapping); the message says what and where. A bug in the caller."""


class UnusableInputError(BrStudioError):
    """An input file a provider can't take (an unsupported format, too large, or too many);
    the message says which file and why. Raised before any budget is reserved."""


class ModelOutputError(ProviderResponseError):
    """A language model answered, but the output can't be used: it doesn't match the requested
    schema, the model refused, or it was cut short. `problems` lists what was wrong.

    The call was charged (`cost_usd`), and its output is never cached. Asking again can give a
    usable answer, so a stage treats this as a gate failure and retries with the problems as
    feedback.
    """

    retryable = True

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        problems: tuple[str, ...],
        cost_usd: Decimal | None = None,
    ) -> None:
        super().__init__(message, provider=provider, cost_usd=cost_usd)
        self.problems = problems


class LedgerError(BrStudioError):
    """A ledger row isn't in the state the caller expected (missing, finished, or has a job)."""


class LicenceError(BrStudioError):
    """Provider terms contradict what `licences` already holds for the same version."""


class OfflineModeError(BrStudioError):
    """A real provider adapter was asked for while offline mode (BR_OFFLINE, --offline) is on."""


class ProviderUnavailableError(BrStudioError):
    """No real adapter exists for a capability yet; the message names what's missing."""


class MediaProbeError(BrStudioError):
    """A media file couldn't be read or measured (by FFprobe, or by our own WAV reader)."""


class MediaToolMissingError(MediaProbeError):
    """FFprobe isn't installed, so nothing could be read; the file itself may be fine."""


class RenderError(BrStudioError):
    """An editor couldn't render a plan: every encoder failed, or the output isn't a usable file."""


class EditorCapabilityError(BrStudioError):
    """An edit plan needs something its editor can't do yet; the message names what."""


class FakeProviderError(BrStudioError):
    """A fake provider can't answer: no sample for the requested schema, or FFmpeg failed."""


class LibraryError(BrStudioError):
    """A library folder or file can't be created: a bad slug, a name taken, or a failed link."""


class LibraryIntegrityError(LibraryError):
    """A recorded library file is missing, or its bytes no longer match the SHA-256 on its row."""
