"""Queries on `productions` that more than one layer needs."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import Production


async def find_production(session: AsyncSession, slug: str) -> Production | None:
    """The production with this slug, or None."""
    return await session.scalar(select(Production).where(Production.slug == slug))
