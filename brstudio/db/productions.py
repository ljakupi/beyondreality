"""Queries on `productions` that more than one layer needs."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import Production


async def find_production(session: AsyncSession, slug: str) -> Production | None:
    """The production with this slug, or None."""
    return await session.scalar(select(Production).where(Production.slug == slug))


async def lock_production(session: AsyncSession, production_id: int) -> Production | None:
    """The production, locked (`SELECT … FOR UPDATE`) until the session's transaction ends.

    Budget reservations take this lock, so two calls for one production check and reserve
    one at a time (ADR 0010).
    """
    return await session.scalar(
        select(Production)
        .where(Production.id == production_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
