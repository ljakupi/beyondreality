from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import CostSource, Production, ProviderCallStatus, ProviderName
from brstudio.errors import BudgetPausedError
from brstudio.providers.budget import BudgetGuard
from brstudio.providers.ledger import CallRecord, CostLedger, LedgerLine

pytestmark = pytest.mark.integration


def _record(
    production_id: int | None,
    cost: str,
    *,
    provider: ProviderName = ProviderName.OPENAI,
    model: str = "gpt-test",
    status: ProviderCallStatus = ProviderCallStatus.SUCCEEDED,
) -> CallRecord:
    return CallRecord(
        production_id=production_id,
        provider=provider,
        model=model,
        request_hash="c" * 64,
        status=status,
        cost_usd=Decimal(cost),
        cost_source=CostSource.REPORTED,
        latency_ms=250,
    )


async def _production(session: AsyncSession, slug: str = "rings") -> Production:
    production = Production(slug=slug, title="Rings", target_minutes=1.5)
    session.add(production)
    await session.flush()
    await session.refresh(production)
    return production


async def test_ledger_spent_sums_only_that_productions_calls(db_session: AsyncSession) -> None:
    ledger = CostLedger(db_session)
    rings = await _production(db_session, "rings")
    other = await _production(db_session, "other")
    await ledger.record(_record(rings.id, "0.2500"))
    await ledger.record(_record(rings.id, "1.0001"))
    await ledger.record(_record(other.id, "5.0000"))
    await ledger.record(_record(None, "7.0000"))

    spent = await ledger.spent(rings.id)

    assert spent == Decimal("1.2501")


@pytest.mark.parametrize(
    ("costs", "expected"),
    [([], "0.0000"), (["0.1", "0.2"], "0.3000"), (["0.00001"], "0.0001")],
)
async def test_ledger_spent_quantizes_to_four_places(
    db_session: AsyncSession, costs: list[str], expected: str
) -> None:
    ledger = CostLedger(db_session)
    production = await _production(db_session)
    for cost in costs:
        await ledger.record(_record(production.id, cost))

    spent = await ledger.spent(production.id)

    assert str(spent) == expected


async def test_ledger_spent_counts_failed_calls_that_cost_money(db_session: AsyncSession) -> None:
    ledger = CostLedger(db_session)
    production = await _production(db_session)
    await ledger.record(_record(production.id, "0.4000", status=ProviderCallStatus.FAILED))

    assert await ledger.spent(production.id) == Decimal("0.4000")


async def test_ledger_record_rounds_a_fraction_of_a_hundredth_cent_up(
    db_session: AsyncSession,
) -> None:
    ledger = CostLedger(db_session)

    call = await ledger.record(_record(None, "0.00001"))

    assert call.cost_usd == Decimal("0.0001")


@pytest.mark.parametrize("cost", ["NaN", "Infinity", "-0.0001"])
async def test_ledger_record_rejects_a_cost_that_is_not_an_amount(
    db_session: AsyncSession, cost: str
) -> None:
    ledger = CostLedger(db_session)

    with pytest.raises(ValueError, match="cost"):
        await ledger.record(_record(None, cost))


async def test_ledger_record_returns_the_saved_row(db_session: AsyncSession) -> None:
    ledger = CostLedger(db_session)

    call = await ledger.record(_record(None, "0.0100"))

    assert isinstance(call.id, int)
    assert (call.provider, call.cost_source, call.latency_ms) == (
        ProviderName.OPENAI,
        CostSource.REPORTED,
        250,
    )


async def test_ledger_summary_groups_calls_by_provider_and_model(
    db_session: AsyncSession,
) -> None:
    ledger = CostLedger(db_session)
    production = await _production(db_session)
    await ledger.record(_record(production.id, "0.1000", model="gpt-a"))
    await ledger.record(_record(production.id, "0.2000", model="gpt-a"))
    await ledger.record(_record(production.id, "0.0500", provider=ProviderName.ANTHROPIC))

    summary = await ledger.summary(production.id)

    assert (summary.total_usd, summary.calls) == (Decimal("0.3500"), 3)
    assert summary.lines == (
        LedgerLine(ProviderName.ANTHROPIC, "gpt-test", 1, Decimal("0.0500")),
        LedgerLine(ProviderName.OPENAI, "gpt-a", 2, Decimal("0.3000")),
    )


async def test_ledger_summary_of_a_production_without_calls_is_zero(
    db_session: AsyncSession,
) -> None:
    production = await _production(db_session)

    summary = await CostLedger(db_session).summary(production.id)

    assert (str(summary.total_usd), summary.calls, summary.lines) == ("0.0000", 0, ())


async def test_budget_guard_with_the_ledger_pauses_at_ninety_percent(
    db_session: AsyncSession,
) -> None:
    ledger = CostLedger(db_session)
    production = await _production(db_session)
    await ledger.record(_record(production.id, "18.0000"))

    with pytest.raises(BudgetPausedError):
        await BudgetGuard(ledger).check(production, Decimal("0"))
