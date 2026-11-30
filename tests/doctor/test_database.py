import pytest
from alembic import command
from sqlalchemy import URL

from brstudio.db.migrate import alembic_config
from brstudio.doctor.base import Status
from brstudio.doctor.database import MigrationsCheck, PostgresCheck
from tests.db_fixtures import ThrowawayDatabase

UNREACHABLE = "postgresql+psycopg://brstudio:hunter2@127.0.0.1:1/brstudio"
FIRST_REVISION = "c1b5fa3a11c5"


def _url(url: URL) -> str:
    return url.render_as_string(hide_password=False)


async def test_postgres_check_fails_with_the_password_masked() -> None:
    result = await PostgresCheck(UNREACHABLE).run()

    assert result.status is Status.FAIL
    assert "hunter2" not in repr(result)
    assert "brstudio:***@127.0.0.1:1" in result.detail


async def test_migrations_check_fails_when_postgres_is_unreachable() -> None:
    result = await MigrationsCheck(UNREACHABLE).run()

    assert result.status is Status.FAIL
    assert "hunter2" not in repr(result)


@pytest.mark.integration
async def test_postgres_check_reports_the_server_version(migrated_database: URL) -> None:
    result = await PostgresCheck(_url(migrated_database)).run()

    assert result.status is Status.OK
    assert result.detail.split(".")[0].isdigit()


@pytest.mark.integration
async def test_migrations_check_passes_at_head(migrated_database: URL) -> None:
    result = await MigrationsCheck(_url(migrated_database)).run()

    assert result.status is Status.OK
    assert result.detail.startswith("at head ")


@pytest.mark.integration
async def test_migrations_check_fails_on_an_unmigrated_database(
    fresh_database: ThrowawayDatabase,
) -> None:
    with fresh_database() as url:
        result = await MigrationsCheck(_url(url)).run()

    assert (result.status, result.detail) == (Status.FAIL, "no migrations applied")
    assert result.hint == "uv run alembic upgrade head"


@pytest.mark.integration
async def test_migrations_check_fails_behind_head(fresh_database: ThrowawayDatabase) -> None:
    with fresh_database() as url:
        command.upgrade(alembic_config(url), FIRST_REVISION)
        result = await MigrationsCheck(_url(url)).run()

    assert result.status is Status.FAIL
    assert result.detail.startswith(f"at {FIRST_REVISION}, head is ")
