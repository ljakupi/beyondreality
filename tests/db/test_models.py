from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import (
    Idea,
    IdeaStatus,
    Pillar,
    Production,
    ProductionFormat,
    ProductionState,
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


async def test_production_starts_unspent_created_documentary(db_session: AsyncSession) -> None:
    production = _production()
    db_session.add(production)
    await db_session.flush()
    await db_session.refresh(production)

    assert (production.spent_usd, production.state, production.format) == (
        Decimal("0.0000"),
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
