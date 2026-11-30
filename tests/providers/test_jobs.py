import pytest

from brstudio.config.models import Provider
from brstudio.errors import ProviderJobFailedError, ProviderPollTimeoutError
from brstudio.providers.calls import CallOutcome
from brstudio.providers.jobs import PollPolicy, poll_until_done
from tests.fakes.clock import FakeClock

POLICY = PollPolicy(first_interval_s=2.0, multiplier=2.0, max_interval_s=10.0, deadline_s=60.0)


class Job:
    """An AsyncJob that is pending for `pending` polls, then done (or failed)."""

    def __init__(self, pending: int, *, fail: bool = False) -> None:
        self.pending = pending
        self.fail = fail
        self.submitted = 0
        self.polled: list[str] = []

    async def submit(self) -> str:
        self.submitted += 1
        return "job-1"

    async def poll(self, job_id: str) -> CallOutcome | None:
        self.polled.append(job_id)
        if len(self.polled) <= self.pending:
            return None
        if self.fail:
            raise ProviderJobFailedError("render failed", provider="higgsfield", job_id=job_id)
        return CallOutcome({"url": "done.mp4"})


async def _poll(job: Job, clock: FakeClock) -> CallOutcome:
    return await poll_until_done(
        job, "job-1", provider=Provider.HIGGSFIELD, policy=POLICY, clock=clock
    )


async def test_poll_until_done_returns_the_outcome_once_the_job_finishes() -> None:
    job, clock = Job(pending=2), FakeClock()

    outcome = await _poll(job, clock)

    assert (outcome.response, job.polled) == ({"url": "done.mp4"}, ["job-1"] * 3)


async def test_poll_until_done_backs_off_up_to_the_max_interval() -> None:
    job, clock = Job(pending=5), FakeClock()

    await _poll(job, clock)

    assert clock.sleeps == [2.0, 4.0, 8.0, 10.0, 10.0, 10.0]


async def test_poll_until_done_raises_a_timeout_at_the_deadline() -> None:
    job, clock = Job(pending=1000), FakeClock()

    with pytest.raises(ProviderPollTimeoutError) as caught:
        await _poll(job, clock)

    assert (caught.value.job_id, clock.monotonic()) == ("job-1", 60.0)


async def test_poll_until_done_never_sleeps_past_the_deadline() -> None:
    job, clock = Job(pending=1000), FakeClock()

    with pytest.raises(ProviderPollTimeoutError):
        await _poll(job, clock)

    assert sum(clock.sleeps) == POLICY.deadline_s


async def test_poll_until_done_lets_a_failed_job_raise() -> None:
    with pytest.raises(ProviderJobFailedError):
        await _poll(Job(pending=0, fail=True), FakeClock())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"first_interval_s": 0.0},
        {"multiplier": 0.5},
        {"max_interval_s": 1.0, "first_interval_s": 2.0},
        {"deadline_s": 0.0},
    ],
)
def test_poll_policy_rejects_nonsense_settings(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="PollPolicy"):
        PollPolicy(**kwargs)
