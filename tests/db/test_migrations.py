from collections.abc import Callable
from contextlib import AbstractContextManager

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import URL, create_engine, inspect
from sqlalchemy.pool import NullPool

from brstudio.db.migrate import alembic_config
from brstudio.db.models import Base

pytestmark = pytest.mark.integration

APP_TABLES = {"ideas", "productions"}

type FreshDatabase = Callable[[], AbstractContextManager[URL]]


def _tables(url: URL) -> set[str]:
    engine = create_engine(url, poolclass=NullPool)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_head_creates_tables_on_empty_database(fresh_database: FreshDatabase) -> None:
    with fresh_database() as url:
        command.upgrade(alembic_config(url), "head")

        assert _tables(url) >= APP_TABLES | {"alembic_version"}


def test_downgrade_base_removes_every_app_table(fresh_database: FreshDatabase) -> None:
    with fresh_database() as url:
        command.upgrade(alembic_config(url), "head")

        command.downgrade(alembic_config(url), "base")

        assert _tables(url) & APP_TABLES == set()


def test_upgrade_after_downgrade_recreates_tables(fresh_database: FreshDatabase) -> None:
    with fresh_database() as url:
        config = alembic_config(url)
        command.upgrade(config, "head")
        command.downgrade(config, "base")

        command.upgrade(config, "head")

        assert _tables(url) >= APP_TABLES


def test_models_match_migrations(migrated_database: URL) -> None:
    engine = create_engine(migrated_database, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection, opts={"compare_type": True, "compare_server_default": True}
            )
            diff = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()

    assert diff == []
