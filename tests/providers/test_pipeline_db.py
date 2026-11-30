"""The pipeline against Postgres: what a killed run leaves behind is enough to resume it."""

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.config.models import Provider
from brstudio.db.models import CostSource, Production, ProviderCall, ProviderCallStatus
from brstudio.errors import ProviderPollTimeoutError
from brstudio.providers.cache import ResponseCache
from brstudio.providers.call_ledger import PostgresCallLedger
from brstudio.providers.calls import CallOutcome, CallSpec
from brstudio.providers.jobs import PollPolicy
from brstudio.providers.pipeline import CallPipeline
from tests.fakes.clock import FakeClock

pytestmark = pytest.mark.integration


class Job:
    """An AsyncJob that reads the job id back from a fresh database session at every poll."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], polls_until_done: int) -> None:
        self.sessions = sessions
        self.polls_until_done = polls_until_done
        self.submitted = 0
        self.committed_ids: list[str | None] = []

    async def submit(self) -> str:
        self.submitted += 1
        return f"job-{self.submitted}"

    async def poll(self, job_id: str) -> CallOutcome | None:
        async with self.sessions() as session:
            self.committed_ids.append(await session.scalar(select(ProviderCall.external_job_id)))
        if len(self.committed_ids) < self.polls_until_done:
            return None
        return CallOutcome({"clip": f"{job_id}.mp4"}, cost_usd=Decimal("0.42"))


async def _production(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions.begin() as session:
        production = Production(slug="rings", title="Rings", target_minutes=1.5)
        session.add(production)
        await session.flush()
        return production.id


def _pipeline(sessions: async_sessionmaker[AsyncSession], tmp_path: Path) -> CallPipeline:
    return CallPipeline(
        cache=ResponseCache(tmp_path / "_cache"),
        ledger=PostgresCallLedger(sessions),
        clock=FakeClock(),
        poll_policy=PollPolicy(first_interval_s=1.0, max_interval_s=1.0, deadline_s=3.0),
    )


def _spec(production_id: int) -> CallSpec:
    return CallSpec(
        provider=Provider.HIGGSFIELD,
        model="video-test",
        params={"prompt": "rings"},
        estimate_usd=Decimal("0.50"),
        production_id=production_id,
    )


async def _row(sessions: async_sessionmaker[AsyncSession]) -> ProviderCall:
    async with sessions() as session:
        [row] = await session.scalars(select(ProviderCall))
    return row


async def test_pipeline_commits_the_job_id_before_the_first_poll(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    production_id = await _production(sessions)
    job = Job(sessions, polls_until_done=2)

    await _pipeline(sessions, tmp_path).run_job(_spec(production_id), job)

    assert job.committed_ids == ["job-1", "job-1"]
    row = await _row(sessions)
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.SUCCEEDED,
        Decimal("0.4200"),
        CostSource.REPORTED,
    )
    assert row.latency_ms is not None


async def test_pipeline_rerun_resumes_a_job_left_open_instead_of_resubmitting(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    production_id = await _production(sessions)
    job = Job(sessions, polls_until_done=5)
    with pytest.raises(ProviderPollTimeoutError):
        await _pipeline(sessions, tmp_path).run_job(_spec(production_id), job)
    assert (await _row(sessions)).status is ProviderCallStatus.SUBMITTED

    result = await _pipeline(sessions, tmp_path).run_job(_spec(production_id), job)

    assert (job.submitted, result.response) == (1, {"clip": "job-1.mp4"})
    row = await _row(sessions)
    assert (row.status, row.external_job_id) == (ProviderCallStatus.SUCCEEDED, "job-1")
