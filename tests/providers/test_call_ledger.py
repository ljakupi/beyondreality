import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brstudio.config.models import Provider
from brstudio.db.models import CostSource, Production, ProviderCall, ProviderCallStatus
from brstudio.db.productions import lock_production
from brstudio.errors import BudgetExceededError, BudgetPausedError, LedgerError
from brstudio.providers.call_ledger import CallEnd, PostgresCallLedger
from brstudio.providers.calls import CallSpec

pytestmark = pytest.mark.integration

HASH = "a" * 64


async def _production(sessions: async_sessionmaker[AsyncSession], budget: str = "1.00") -> int:
    async with sessions.begin() as session:
        production = Production(
            slug="rings", title="Rings", target_minutes=1.5, budget_usd=Decimal(budget)
        )
        session.add(production)
        await session.flush()
        return production.id


def _spec(production_id: int | None, estimate: str = "0.60") -> CallSpec:
    return CallSpec(
        provider=Provider.HIGGSFIELD,
        model="video-test",
        params={"prompt": "rings"},
        estimate_usd=Decimal(estimate),
        production_id=production_id,
    )


async def _rows(sessions: async_sessionmaker[AsyncSession]) -> list[ProviderCall]:
    async with sessions() as session:
        return list(await session.scalars(select(ProviderCall).order_by(ProviderCall.id)))


async def _lock_waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        count = await connection.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
        )
    return int(count or 0)


async def test_call_ledger_reserve_commits_a_submitted_row_carrying_the_estimate(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    production_id = await _production(sessions)

    call_id = await PostgresCallLedger(sessions).reserve(_spec(production_id), HASH)

    [row] = await _rows(sessions)
    assert (row.id, row.status, row.cost_usd, row.cost_source, row.request_hash) == (
        call_id,
        ProviderCallStatus.SUBMITTED,
        Decimal("0.6000"),
        CostSource.ESTIMATE,
        HASH,
    )


async def test_call_ledger_reserve_lets_only_one_of_two_concurrent_calls_through(
    engine: AsyncEngine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    # $1 budget, two $0.60 calls: together they'd overspend, so exactly one may reserve.
    production_id = await _production(sessions, budget="1.00")
    ledger = PostgresCallLedger(sessions)
    async with sessions() as holder:
        # Hold the production lock so both reservations start and queue up behind it.
        await lock_production(holder, production_id)
        calls = [asyncio.create_task(ledger.reserve(_spec(production_id), HASH)) for _ in range(2)]
        async with asyncio.timeout(10):
            while await _lock_waiters(engine) < 2:
                await asyncio.sleep(0.02)
        await holder.rollback()
    results = await asyncio.gather(*calls, return_exceptions=True)

    assert sorted(type(result).__name__ for result in results) == ["BudgetExceededError", "int"]
    assert [row.cost_usd for row in await _rows(sessions)] == [Decimal("0.6000")]


async def test_call_ledger_reserve_counts_calls_in_flight_toward_the_pause(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    production_id = await _production(sessions, budget="1.00")
    ledger = PostgresCallLedger(sessions)
    await ledger.reserve(_spec(production_id, "0.90"), HASH)

    with pytest.raises(BudgetPausedError):
        await ledger.reserve(_spec(production_id, "0"), HASH)


async def test_call_ledger_reserve_uses_the_configured_pause_fraction(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    production_id = await _production(sessions, budget="1.00")
    ledger = PostgresCallLedger(sessions, pause_fraction=Decimal("0.50"))
    await ledger.reserve(_spec(production_id, "0.50"), HASH)

    with pytest.raises(BudgetPausedError):
        await ledger.reserve(_spec(production_id, "0"), HASH)


async def test_call_ledger_reserve_refuses_a_call_over_budget_without_writing_a_row(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    production_id = await _production(sessions, budget="0.50")

    with pytest.raises(BudgetExceededError):
        await PostgresCallLedger(sessions).reserve(_spec(production_id, "0.60"), HASH)

    assert await _rows(sessions) == []


async def test_call_ledger_reserve_refuses_an_unknown_production(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(LedgerError, match="production 999"):
        await PostgresCallLedger(sessions).reserve(_spec(999), HASH)


async def test_call_ledger_reserve_records_a_call_without_a_production_unchecked(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await PostgresCallLedger(sessions).reserve(_spec(None, "50"), HASH)

    [row] = await _rows(sessions)
    assert (row.production_id, row.cost_usd) == (None, Decimal("50.0000"))


async def test_call_ledger_attach_job_is_visible_to_a_new_session_at_once(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ledger = PostgresCallLedger(sessions)
    production_id = await _production(sessions)
    call_id = await ledger.reserve(_spec(production_id), HASH)

    await ledger.attach_job(call_id, "job-1")

    found = await PostgresCallLedger(sessions).open_job(production_id, HASH)
    assert found is not None
    assert (found.call_id, found.job_id) == (call_id, "job-1")


async def test_call_ledger_finish_commits_the_final_cost(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ledger = PostgresCallLedger(sessions)
    call_id = await ledger.reserve(_spec(None), HASH)

    await ledger.finish(
        call_id, CallEnd(ProviderCallStatus.SUCCEEDED, Decimal("0.55"), CostSource.REPORTED)
    )

    [row] = await _rows(sessions)
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.SUCCEEDED,
        Decimal("0.5500"),
        CostSource.REPORTED,
    )
