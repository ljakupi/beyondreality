"""Retries for provider HTTP calls: only 429, 5xx and no-response failures, with jittered backoff.

A 429 or 503 that says `Retry-After` is waited out exactly; otherwise the wait before retry n is
drawn uniformly from [0, min(max_delay, base * 2^(n-1))] ("full jitter"), so parallel calls that
failed together don't retry together. Any other 4xx means the request itself is wrong, so it
fails at once. Every failure becomes a typed ProviderError the call pipeline knows how to cost.

A request that failed before it left (no connection) is always safe to send again. One that may
have reached the vendor (a read timeout, a connection dropped mid-answer) may already be running
or charged: a policy with `resend_unanswered=False` gives up on those instead, for generation
calls that carry no idempotency key.
"""

import random
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from brstudio.config.models import Provider
from brstudio.errors import (
    ProviderError,
    ProviderRateLimitedError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderServerError,
    ProviderTimeoutError,
)
from brstudio.logging import get_logger
from brstudio.providers.clock import Clock

# Failures that happen before any of the request is sent: the vendor never saw it.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
# Enough of an error body to say what went wrong, without dumping a large payload into logs.
ERROR_BODY_CHARS = 300


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """How many times to try a request and how long to wait between tries."""

    max_attempts: int = 5  # tries in all, including the first
    base_delay_s: float = 1.0
    max_delay_s: float = 60.0
    # A longer Retry-After isn't waited out: the call fails, and its stage decides what to do.
    max_retry_after_s: float = 300.0
    # False: don't resend a request that may have reached the vendor but got no answer.
    resend_unanswered: bool = True

    def __post_init__(self) -> None:
        if self.max_attempts < 1 or self.base_delay_s < 0 or self.max_delay_s <= 0:
            raise ValueError(f"invalid RetryPolicy: {self}")
        if self.max_retry_after_s < 0:
            raise ValueError(f"invalid RetryPolicy: {self}")

    def backoff_s(self, retry: int, rng: random.Random) -> float:
        """The jittered wait before retry number `retry` (1 for the first retry)."""
        ceiling = min(self.max_delay_s, self.base_delay_s * 2 ** (retry - 1))
        return rng.uniform(0, ceiling)


def parse_retry_after(value: str, now: datetime) -> float | None:
    """Seconds to wait from a Retry-After header (delta-seconds or an HTTP date), or None."""
    text = value.strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:  # "-0000" means UTC with no zone stated
            when = when.replace(tzinfo=UTC)
        return max(0.0, (when - now).total_seconds())
    return seconds if seconds >= 0 else None


class RetryingSender:
    """Sends requests through an httpx client, retrying what's worth retrying."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        provider: Provider,
        clock: Clock,
        policy: RetryPolicy | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._client = client
        self._provider = provider
        self._clock = clock
        self._policy = policy or RetryPolicy()
        self._rng = rng or random.Random()

    @property
    def policy(self) -> RetryPolicy:
        """How this sender retries."""
        return self._policy

    async def send(self, request: httpx.Request) -> httpx.Response:
        """The first successful (2xx) response, or the typed error of the last try."""
        attempt = 1
        while True:
            try:
                return await self._try(request)
            except ProviderError as error:
                wait = self._wait_before_retry(error, attempt)
                if wait is None:
                    raise
                get_logger().warning(
                    "provider.retry",
                    provider=self._provider.value,
                    url=str(request.url.copy_with(query=None)),
                    attempt=attempt,
                    status_code=error.status_code,
                    error=type(error).__name__,
                    wait_s=round(wait, 3),
                )
                await self._clock.sleep(wait)
                attempt += 1

    async def _try(self, request: httpx.Request) -> httpx.Response:
        try:
            response = await self._client.send(request)
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as error:
            raise ProviderTimeoutError(
                f"{self._provider.value}: no response from {request.url.host} "
                f"({type(error).__name__})",
                provider=self._provider.value,
            ) from error
        if response.is_success:
            return response
        raise self._error_for(response)

    def _error_for(self, response: httpx.Response) -> ProviderError:
        status = response.status_code
        message = f"{self._provider.value}: HTTP {status}: {response.text[:ERROR_BODY_CHARS]}"
        name = self._provider.value
        header = response.headers.get("Retry-After")
        retry_after = None if header is None else parse_retry_after(header, self._clock.now())
        if response.is_redirect:  # clients don't follow redirects; an API shouldn't send them
            return ProviderResponseError(message, provider=name, status_code=status)
        if status == httpx.codes.TOO_MANY_REQUESTS:
            return ProviderRateLimitedError(message, provider=name, retry_after_s=retry_after)
        if status >= httpx.codes.INTERNAL_SERVER_ERROR:
            return ProviderServerError(
                message, provider=name, status_code=status, retry_after_s=retry_after
            )
        body = response.text[:ERROR_BODY_CHARS]
        return ProviderRequestError(message, provider=name, status_code=status, body=body)

    def _wait_before_retry(self, error: ProviderError, attempt: int) -> float | None:
        """How long to wait before trying again, or None to give up and raise `error`."""
        if not error.retryable or attempt >= self._policy.max_attempts:
            return None
        if not self._policy.resend_unanswered and _may_have_arrived(error):
            return None
        retry_after = error.retry_after_s
        if retry_after is None:
            return self._policy.backoff_s(attempt, self._rng)
        if retry_after > self._policy.max_retry_after_s:
            return None
        return retry_after


def _may_have_arrived(error: ProviderError) -> bool:
    """Whether a no-response failure happened after the request may have reached the vendor."""
    return isinstance(error, ProviderTimeoutError) and not isinstance(error.__cause__, _NEVER_SENT)
