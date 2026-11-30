"""Database fixtures: a throwaway, migrated database per session and a rolled-back session per test.

Loaded as a pytest plugin by the root conftest, so any test package can use them.
The configured server (BR_DATABASE_URL) is only used to create and drop `brstudio_test_*`
databases; the database it names is never touched.
"""

import os
import secrets
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from alembic import command
from sqlalchemy import URL, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from brstudio.config.settings import load_settings, mask_url_password
from brstudio.db.migrate import alembic_config


@contextmanager
def throwaway_database(server: URL) -> Iterator[URL]:
    """Create an empty `brstudio_test_<random>` database and drop it afterwards."""
    name = f"brstudio_test_{secrets.token_hex(4)}"
    admin = create_engine(server.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        yield server.set(database=name)
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture(scope="session")
def database_server() -> URL:
    """The configured Postgres server. Skips DB tests locally if it's down; fails them in CI."""
    url = make_url(str(load_settings().database_url))
    probe = create_engine(url.set(database="postgres"), poolclass=NullPool)
    try:
        with probe.connect():
            pass
    except OperationalError as error:
        where = mask_url_password(url.render_as_string(hide_password=False))
        message = f"Postgres is not reachable at {where} ({error.orig}). See docs/setup.md."
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)
    finally:
        probe.dispose()
    return url


type ThrowawayDatabase = Callable[[], AbstractContextManager[URL]]


@pytest.fixture
def fresh_database(database_server: URL) -> ThrowawayDatabase:
    """A factory for an empty throwaway database, for tests that migrate it themselves."""
    return lambda: throwaway_database(database_server)


@pytest.fixture
def fresh_database_migrated(database_server: URL) -> Iterator[URL]:
    """A migrated database of the test's own, for tests that must commit."""
    with throwaway_database(database_server) as url:
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture(scope="session")
def migrated_database(database_server: URL) -> Iterator[URL]:
    """A throwaway database upgraded to the latest migration, shared by the session."""
    with throwaway_database(database_server) as url:
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture
async def db_session(migrated_database: URL) -> AsyncIterator[AsyncSession]:
    """A session in a transaction that is rolled back after the test, so no rows leak."""
    engine = create_async_engine(migrated_database, poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()
    await engine.dispose()
