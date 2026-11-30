"""The async engine and session factory. The CLI creates one engine per process, passed down."""

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_db_engine(database_url: str | URL, *, echo: bool = False) -> AsyncEngine:
    """An async engine (psycopg 3). Pre-ping lets it survive a restarted Postgres."""
    return create_async_engine(database_url, pool_pre_ping=True, echo=echo)


def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Sessions that keep loaded attributes after commit, because async code can't lazy-load."""
    return async_sessionmaker(engine, expire_on_commit=False)
