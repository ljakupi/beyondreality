from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import (
    CostSource,
    Idea,
    IdeaStatus,
    Pillar,
    Production,
    ProductionFormat,
    ProductionState,
    ProviderCall,
    ProviderCallStatus,
    ProviderName,
)

pytestmark = pytest.mark.integration


def _production(slug: str = "earth-rings") -> Production:
    return Production(slug=slug, title="What If Earth Had Rings?", target_minutes=12.0)


async def test_production_budget_defaults_to_twenty_dollars(db_session: AsyncSession) -> None:
    production = _production()
    db_session.add(production)
    await db_session.flush()
    await db_session.refresh(production)

    assert production.budget_usd == Decimal("20.0000")


async def test_production_starts_as_created_documentary(db_session: AsyncSession) -> None:
    production = _production()
    db_session.add(production)
    await db_session.flush()
    await db_session.refresh(production)

    assert (production.state, production.format) == (
        ProductionState.CREATED,
        ProductionFormat.DOCUMENTARY,
    )


async def test_production_gets_identity_id_and_timestamps(db_session: AsyncSession) -> None:
    production = _production()
    db_session.add(production)
    await db_session.flush()
    await db_session.refresh(production)

    assert isinstance(production.id, int)
    assert production.created_at.tzinfo is not None
    assert production.updated_at is not None


async def test_production_slug_is_unique(db_session: AsyncSession) -> None:
    db_session.add_all([_production("same"), _production("same")])

    with pytest.raises(IntegrityError, match="uq_productions_slug"):
        await db_session.flush()


async def test_production_rejects_negative_budget(db_session: AsyncSession) -> None:
    production = _production()
    production.budget_usd = Decimal("-1")
    db_session.add(production)

    with pytest.raises(IntegrityError, match="ck_productions_budget_usd_non_negative"):
        await db_session.flush()


async def test_production_keeps_running_when_its_idea_is_deleted(db_session: AsyncSession) -> None:
    idea = Idea(title="Rings", pillar=Pillar.SCIENCE)
    db_session.add(idea)
    await db_session.flush()
    production = _production()
    production.idea_id = idea.id
    db_session.add(production)
    await db_session.flush()

    await db_session.delete(idea)
    await db_session.flush()
    await db_session.refresh(production)

    assert production.idea_id is None


async def test_idea_defaults_to_backlog_with_empty_signals(db_session: AsyncSession) -> None:
    idea = Idea(title="Rings", pillar=Pillar.SCIENCE)
    db_session.add(idea)
    await db_session.flush()
    await db_session.refresh(idea)

    assert (idea.status, idea.signals) == (IdeaStatus.BACKLOG, {})


async def test_database_rejects_unknown_pillar(db_session: AsyncSession) -> None:
    insert = text("INSERT INTO ideas (title, pillar) VALUES ('Rings', 'astrology')")

    with pytest.raises(IntegrityError, match="ck_ideas_pillar"):
        await db_session.execute(insert)


# --- provider_calls -----------------------------------------------------------------

HASH = "a" * 64


def _call(production_id: int | None = None, cost: str = "0.0100") -> ProviderCall:
    return ProviderCall(
        production_id=production_id,
        provider=ProviderName.OPENAI,
        model="gpt-test",
        request_hash=HASH,
        status=ProviderCallStatus.SUCCEEDED,
        cost_usd=Decimal(cost),
        cost_source=CostSource.REPORTED,
        latency_ms=120,
    )


async def test_provider_call_stores_cost_with_four_decimal_places(
    db_session: AsyncSession,
) -> None:
    call = _call(cost="0.12345")
    db_session.add(call)
    await db_session.flush()
    await db_session.refresh(call)

    assert call.cost_usd == Decimal("0.1235")


async def test_provider_call_rejects_negative_cost(db_session: AsyncSession) -> None:
    db_session.add(_call(cost="-0.0001"))

    with pytest.raises(IntegrityError, match="ck_provider_calls_cost_usd_non_negative"):
        await db_session.flush()


async def test_provider_call_rejects_negative_latency(db_session: AsyncSession) -> None:
    call = _call()
    call.latency_ms = -1
    db_session.add(call)

    with pytest.raises(IntegrityError, match="ck_provider_calls_latency_ms_non_negative"):
        await db_session.flush()


@pytest.mark.parametrize("request_hash", ["a" * 63, "A" * 64, "g" * 64])
async def test_provider_call_rejects_a_request_hash_that_is_not_sha256_hex(
    db_session: AsyncSession, request_hash: str
) -> None:
    call = _call()
    call.request_hash = request_hash
    db_session.add(call)

    with pytest.raises(IntegrityError, match="ck_provider_calls_request_hash_sha256_hex"):
        await db_session.flush()


async def test_provider_call_outlives_its_production(db_session: AsyncSession) -> None:
    production = _production()
    db_session.add(production)
    await db_session.flush()
    call = _call(production.id)
    db_session.add(call)
    await db_session.flush()

    await db_session.delete(production)
    await db_session.flush()
    await db_session.refresh(call)

    assert (call.production_id, call.cost_usd) == (None, Decimal("0.0100"))


async def test_database_rejects_unknown_provider(db_session: AsyncSession) -> None:
    insert = text(
        "INSERT INTO provider_calls (provider, model, request_hash, status, cost_source) "
        f"VALUES ('acme', 'm', '{HASH}', 'succeeded', 'reported')"
    )

    with pytest.raises(IntegrityError, match="ck_provider_calls_provider_name"):
        await db_session.execute(insert)
