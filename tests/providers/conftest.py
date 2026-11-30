"""Fixtures for provider tests whose code commits (the call ledger and the pipeline)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool


@pytest.fixture
async def engine(fresh_database_migrated: URL) -> AsyncIterator[AsyncEngine]:
    """An engine on a migrated database of the test's own, because the code under test commits."""
    engine = create_async_engine(fresh_database_migrated, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Sessions like the app's: attributes survive a commit."""
    return async_sessionmaker(engine, expire_on_commit=False)
