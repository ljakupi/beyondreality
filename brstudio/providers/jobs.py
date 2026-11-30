"""Async provider jobs (video, music): submit, then poll at a growing interval up to a deadline."""

from dataclasses import dataclass
from typing import Protocol

from brstudio.config.models import Provider
from brstudio.errors import ProviderPollTimeoutError
from brstudio.logging import get_logger
from brstudio.providers.calls import CallOutcome
from brstudio.providers.clock import Clock


class AsyncJob(Protocol):
    """One submit-then-poll request, as an adapter implements it.

    `poll` returns None while the job runs and the outcome once it's done. A job that ends
    without a result raises ProviderJobFailedError. Both send through a RetryingSender.
    """

    async def submit(self) -> str:
        """Start the job and return the provider's job id."""
        ...

    async def poll(self, job_id: str) -> CallOutcome | None:
        """Ask once whether the job is done."""
        ...


@dataclass(frozen=True, slots=True)
class PollPolicy:
    """How often to poll, and how long a job may take before we give up waiting."""

    first_interval_s: float = 2.0
    multiplier: float = 1.5
    max_interval_s: float = 30.0
    deadline_s: float = 900.0  # 15 minutes; a long video render can override it

    def __post_init__(self) -> None:
        if (
            self.first_interval_s <= 0
            or self.multiplier < 1
            or self.max_interval_s < self.first_interval_s
            or self.deadline_s <= 0
        ):
            raise ValueError(f"invalid PollPolicy: {self}")


async def poll_until_done(
    job: AsyncJob, job_id: str, *, provider: Provider, policy: PollPolicy, clock: Clock
) -> CallOutcome:
    """Wait, poll, repeat, until the job is done or `policy.deadline_s` has passed.

    The deadline counts from this call, so a resumed job gets a fresh one.
    """
    started = clock.monotonic()
    interval = policy.first_interval_s
    log = get_logger().bind(provider=provider.value, job_id=job_id)
    while True:
        remaining = policy.deadline_s - (clock.monotonic() - started)
        if remaining <= 0:
            log.warning("provider.job_poll_timeout", deadline_s=policy.deadline_s)
            raise ProviderPollTimeoutError(
                f"{provider.value} job {job_id} wasn't done after {policy.deadline_s:g} s; "
                "it stays recorded, so a rerun resumes it",
                provider=provider.value,
                job_id=job_id,
            )
        await clock.sleep(min(interval, remaining))
        outcome = await job.poll(job_id)
        if outcome is not None:
            log.info("provider.job_done", waited_s=round(clock.monotonic() - started, 3))
            return outcome
        interval = min(interval * policy.multiplier, policy.max_interval_s)
