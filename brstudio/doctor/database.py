"""Database checks: Postgres is reachable, and its schema is at the latest migration."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection

from brstudio.config.settings import mask_url_password
from brstudio.db.engine import create_db_engine
from brstudio.db.migrate import alembic_config
from brstudio.doctor.base import CheckResult, Status

_START_POSTGRES = "Start it with `brew services start postgresql@17` (see docs/setup.md)."
_MIGRATE = "uv run alembic upgrade head"
# Alembic's default version table; env.py doesn't rename it.
_VERSION_TABLE = "alembic_version"


@asynccontextmanager
async def _connect(database_url: str) -> AsyncIterator[AsyncConnection]:
    """One connection on a throwaway engine, disposed afterwards."""
    engine = create_db_engine(database_url)
    try:
        async with engine.connect() as connection:
            yield connection
    finally:
        await engine.dispose()


def _unreachable(name: str, database_url: str, error: OperationalError) -> CheckResult:
    """A FAIL row for a connection error. The URL's password is masked."""
    where = mask_url_password(database_url)
    return CheckResult(name, Status.FAIL, f"can't reach {where} ({error.orig})", _START_POSTGRES)


@dataclass(frozen=True, slots=True)
class PostgresCheck:
    """Postgres at BR_DATABASE_URL accepts connections; reports its version."""

    database_url: str
    name: str = "postgres"

    async def run(self) -> CheckResult:
        """OK with the server version, FAIL if it can't connect."""
        try:
            async with _connect(self.database_url) as connection:
                version = await connection.scalar(text("SHOW server_version"))
        except OperationalError as error:
            return _unreachable(self.name, self.database_url, error)
        return CheckResult(
            self.name, Status.OK, f"{version} at {mask_url_password(self.database_url)}"
        )


def _current_heads(connection: Connection) -> tuple[str, ...]:
    """The revisions the database is at. Read directly: MigrationContext logs at INFO."""
    if not inspect(connection).has_table(_VERSION_TABLE):
        return ()
    rows = connection.execute(text(f"SELECT version_num FROM {_VERSION_TABLE}"))
    return tuple(rows.scalars())


@dataclass(frozen=True, slots=True)
class MigrationsCheck:
    """The database schema is at this code's Alembic head."""

    database_url: str
    name: str = "migrations"

    async def run(self) -> CheckResult:
        """OK at head; FAIL when unmigrated, behind, or on a revision this code doesn't know."""
        heads = set(ScriptDirectory.from_config(alembic_config(self.database_url)).get_heads())
        try:
            async with _connect(self.database_url) as connection:
                current = set(await connection.run_sync(_current_heads))
        except OperationalError as error:
            return _unreachable(self.name, self.database_url, error)
        shown_heads = ", ".join(sorted(heads))
        if current == heads:
            return CheckResult(self.name, Status.OK, f"at head {shown_heads}")
        if not current:
            return CheckResult(self.name, Status.FAIL, "no migrations applied", _MIGRATE)
        detail = f"at {', '.join(sorted(current))}, head is {shown_heads}"
        return CheckResult(self.name, Status.FAIL, detail, _MIGRATE)
