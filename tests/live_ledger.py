"""The ledger every live test records its spending in: one smoke production per pytest run.

The first live test creates a `smoke-live-<UTC time>` production in the configured database
(the dev database, not a throwaway one), with the run's --budget-usd as its budget. Every live
call is then reserved and recorded in `provider_calls` like any other paid call (ADR 0007), so
the budget guard caps the whole run, and `uv run br cost <slug>` shows what it spent. The run
ends with that summary. With Postgres down, live tests fail before spending anything.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from brstudio.config.settings import load_settings, mask_url_password
from brstudio.db.models import Production
from brstudio.providers.call_ledger import PostgresCallLedger
from brstudio.providers.ledger import CostLedger, LedgerSummary
from tests.live_budget import BUDGET_KEY

_SMOKE_KEY = pytest.StashKey["SmokeProduction"]()


@dataclass(frozen=True, slots=True)
class SmokeProduction:
    """The production a live run records its calls under."""

    database_url: str
    production_id: int
    slug: str


@dataclass(frozen=True, slots=True)
class LiveLedger:
    """The smoke production's ledger, for one live test."""

    production_id: int
    ledger: PostgresCallLedger
    sessions: async_sessionmaker[AsyncSession]

    async def spent(self) -> Decimal:
        """What the whole run has spent so far."""
        async with self.sessions() as session:
            return await CostLedger(session).spent(self.production_id)


async def _create(database_url: str, budget: Decimal) -> SmokeProduction:
    slug = f"smoke-live-{datetime.now(UTC):%Y%m%d-%H%M%S}"
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine).begin() as session:
            production = Production(
                slug=slug, title="Live smoke run", target_minutes=1.0, budget_usd=budget
            )
            session.add(production)
            await session.flush()
            return SmokeProduction(database_url, production.id, slug)
    finally:
        await engine.dispose()


async def _smoke_production(config: pytest.Config) -> SmokeProduction:
    """The run's smoke production, created by the first live test with the run's budget.

    Not a fixture, so nothing but `live_ledger` (after its live-only check) can create it.
    """
    existing = config.stash.get(_SMOKE_KEY, None)
    if existing is not None:
        return existing
    budget = config.stash[BUDGET_KEY]
    if budget is None:
        pytest.fail("live tests need --budget-usd")
    url = str(load_settings().database_url)
    try:
        production = await _create(url, budget)
    except (OperationalError, ProgrammingError) as error:
        pytest.fail(
            f"live tests record their spending in the ledger at {mask_url_password(url)}, "
            f"which failed ({type(error.orig).__name__}). Start Postgres and run "
            "`uv run alembic upgrade head` (docs/setup.md).",
            pytrace=False,
        )
    config.stash[_SMOKE_KEY] = production
    return production


@pytest.fixture
async def live_ledger(request: pytest.FixtureRequest) -> AsyncIterator[LiveLedger]:
    """The smoke production's Postgres ledger, for tests marked `live` only."""
    if request.node.get_closest_marker("live") is None:
        pytest.fail("live_ledger writes to the dev database: only tests marked live may use it")
    production = await _smoke_production(request.config)
    engine = create_async_engine(production.database_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    yield LiveLedger(production.production_id, PostgresCallLedger(sessions), sessions)
    await engine.dispose()


async def _summary(production: SmokeProduction) -> LedgerSummary:
    engine = create_async_engine(production.database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine)() as session:
            return await CostLedger(session).summary(production.production_id)
    finally:
        await engine.dispose()


def _calls(n: int) -> str:
    return "1 call" if n == 1 else f"{n} calls"


def summary_lines(slug: str, budget: Decimal, summary: LedgerSummary) -> list[str]:
    """The run's spending: a total, a line per provider and model, and the command to see it."""
    lines = [f"{slug}: ${summary.total_usd:.4f} of ${budget:.2f}, {_calls(summary.calls)}"]
    lines += [
        f"  {line.provider} {line.model}: {_calls(line.calls)}, ${line.cost_usd:.4f}"
        for line in summary.lines
    ]
    return [*lines, f"See it any time with: uv run br cost {slug}"]


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    """After a live run, print what its smoke production spent."""
    production = config.stash.get(_SMOKE_KEY, None)
    budget = config.stash.get(BUDGET_KEY, None)
    if production is None or budget is None:
        return
    summary = asyncio.run(_summary(production))
    terminalreporter.section("live smoke ledger")
    for line in summary_lines(production.slug, budget, summary):
        terminalreporter.write_line(line)
