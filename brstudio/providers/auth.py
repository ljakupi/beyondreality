"""Doctor auth checks: one free, authenticated request per vendor, proving its key works.

They skip the call pipeline on purpose (ADR 0017): nothing is generated or charged, so there is
nothing to reserve or record, and a cached "the key works" would defeat the check. They still
send through RetryingSender, with a short timeout and one retry. httpx's timeout applies to
each phase of a request, and a probe may send several, so each check also has an overall
deadline below the doctor's own 10 s: a vendor that doesn't answer in time is a warning, not a
failure. Answers are reported without their bodies, which could echo a key.
"""

import asyncio
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

import httpx

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.doctor.base import CheckResult, Status
from brstudio.errors import (
    MalformedSecretError,
    ProviderError,
    ProviderRequestError,
    SecretStoreError,
)
from brstudio.providers.clock import Clock
from brstudio.providers.retry import RetryingSender, RetryPolicy

# Each phase (connect, write, read) of each try; the deadline bounds the whole check.
AUTH_TIMEOUT_S: Final = 3.0
AUTH_DEADLINE_S: Final = 8.0
AUTH_RETRY: Final = RetryPolicy(max_attempts=2, base_delay_s=0.5, max_delay_s=1.0)
_REJECTED: Final = frozenset({401, 403})


@dataclass(frozen=True, slots=True)
class Finding:
    """What a probe learned about a key: a status, a detail, and a hint when it isn't OK."""

    status: Status
    detail: str
    hint: str | None = None


class Probe(Protocol):
    """A vendor's free request that proves `key` works, and what its answer means."""

    async def __call__(self, sender: RetryingSender, key: Secret) -> Finding: ...


def auth_request(  # noqa: PLR0913  (an HTTP request's parts, each optional)
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    json: object = None,
    data: Mapping[str, str] | None = None,
    files: Mapping[str, tuple[str, bytes, str]] | None = None,
) -> httpx.Request:
    """A probe's request, with the short auth-check timeout."""
    return httpx.Request(
        method,
        url,
        headers=dict(headers),
        json=json,
        data=data,
        files=files,
        extensions={"timeout": httpx.Timeout(AUTH_TIMEOUT_S).as_dict()},
    )


def store_again(secret: SecretName) -> str:
    """The hint for a key that has to be replaced."""
    return f"Check the key, then store it again: uv run br secrets set {secret.value}"


@dataclass(frozen=True, slots=True)
class AuthCheck:
    """`<vendor> auth` in `br doctor`: runs the vendor's probe with the stored key."""

    provider: Provider
    secret: SecretName
    probe: Probe
    store: SecretStore
    sender: RetryingSender
    offline: bool
    deadline_s: float = AUTH_DEADLINE_S

    @property
    def name(self) -> str:
        return f"{self.provider.value} auth"

    async def run(self) -> CheckResult:
        """OK if the key works; SKIP offline or without a key; FAIL if it's refused."""
        finding = await self._find()
        return CheckResult(self.name, finding.status, finding.detail, finding.hint)

    def _key(self) -> Secret | Finding:
        """The stored key, or why the check is skipped."""
        if self.offline:
            return Finding(Status.SKIP, "offline mode: no requests sent")
        try:
            key = self.store.get(self.secret)
        except SecretStoreError:  # the key row reports it, with the fix
            return Finding(Status.SKIP, "the Keychain couldn't be read")
        if key is None:  # the key row warns, with the command that stores it
            return Finding(Status.SKIP, "no key stored")
        return key

    async def _find(self) -> Finding:
        key = self._key()
        if isinstance(key, Finding):
            return key
        try:
            async with asyncio.timeout(self.deadline_s):
                return await self.probe(self.sender, key)
        except TimeoutError:
            return Finding(
                Status.WARN,
                f"no answer within {self.deadline_s:g} s",
                f"Check the network and {self.provider.value}'s status page, then rerun.",
            )
        except MalformedSecretError as error:
            return Finding(Status.FAIL, str(error))
        except ProviderRequestError as error:
            return self._refused(error)
        except ProviderError as error:  # no answer, 429, 5xx or an answer we can't read
            return Finding(
                Status.WARN,
                f"couldn't check the key: {type(error).__name__}",
                f"Check the network and {self.provider.value}'s status page, then rerun.",
            )

    def _refused(self, error: ProviderRequestError) -> Finding:
        if error.status_code in _REJECTED:
            return Finding(
                Status.FAIL,
                f"the key was refused (HTTP {error.status_code})",
                store_again(self.secret),
            )
        return Finding(Status.FAIL, f"unexpected answer (HTTP {error.status_code})")


def auth_sender(http: httpx.AsyncClient, provider: Provider, clock: Clock) -> RetryingSender:
    """A sender for auth checks: one retry, quickly."""
    return RetryingSender(http, provider=provider, clock=clock, policy=AUTH_RETRY)


async def run_all[T](calls: Sequence[Coroutine[object, object, T]]) -> list[T]:
    """Run a probe's requests together; the first provider error, if any, is raised alone."""
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(call) for call in calls]
    except ExceptionGroup as failed:
        provider_errors = failed.subgroup(ProviderError)
        if provider_errors is None:
            raise
        first = provider_errors.exceptions[0]
        raise first from failed
    return [task.result() for task in tasks]


def model_ids(registry: ModelRegistry, provider: Provider) -> list[str]:
    """The vendor model ids `models.yaml` uses for `provider`, each once, in registry order."""
    specs = registry.models.values()
    return list(dict.fromkeys(s.model_id for s in specs if s.provider is provider))


async def unavailable_models(
    sender: RetryingSender, ids: Sequence[str], request: Callable[[str], httpx.Request]
) -> list[str]:
    """The ids whose `GET /models/{id}` answers 404: models this key can't use."""

    async def missing(model_id: str) -> bool:
        try:
            await sender.send(request(model_id))
        except ProviderRequestError as error:
            if error.status_code == httpx.codes.NOT_FOUND:
                return True
            raise
        return False

    found = await run_all([missing(model_id) for model_id in ids])
    return [model_id for model_id, gone in zip(ids, found, strict=True) if gone]


def models_finding(provider: Provider, ids: Sequence[str], gone: Sequence[str]) -> Finding:
    """OK when every model is there, FAIL naming the ones that aren't."""
    if gone:
        return Finding(
            Status.FAIL,
            f"the key works, but can't use: {', '.join(gone)}",
            f"Check the {provider.value} model ids in brstudio/config/models.yaml and "
            "the key's project access.",
        )
    noun = "model" if len(ids) == 1 else "models"
    return Finding(Status.OK, f"key works; {len(ids)} {noun} in models.yaml available")
