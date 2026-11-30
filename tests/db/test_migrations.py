import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import URL, create_engine, inspect
from sqlalchemy.pool import NullPool

from brstudio.db.migrate import alembic_config
from brstudio.db.models import Base
from tests.db.conftest import ThrowawayDatabase

pytestmark = pytest.mark.integration

APP_TABLES = {"ideas", "productions"}


def _tables(url: URL) -> set[str]:
    engine = create_engine(url, poolclass=NullPool)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _check_constraint_names(url: URL, table: str) -> set[str]:
    engine = create_engine(url, poolclass=NullPool)
    try:
        return {str(check["name"]) for check in inspect(engine).get_check_constraints(table)}
    finally:
        engine.dispose()


def _schema_diff(url: URL) -> list[object]:
    """What autogenerate would change to make the database match the models."""
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection, opts={"compare_type": True, "compare_server_default": True}
            )
            return list(compare_metadata(context, Base.metadata))
    finally:
        engine.dispose()


def test_upgrade_head_creates_tables_on_empty_database(fresh_database: ThrowawayDatabase) -> None:
    with fresh_database() as url:
        command.upgrade(alembic_config(url), "head")

        assert _tables(url) >= APP_TABLES | {"alembic_version"}


def test_downgrade_base_removes_every_app_table(fresh_database: ThrowawayDatabase) -> None:
    with fresh_database() as url:
        command.upgrade(alembic_config(url), "head")

        command.downgrade(alembic_config(url), "base")

        assert _tables(url) & APP_TABLES == set()


def test_upgrade_after_downgrade_restores_the_full_schema(
    fresh_database: ThrowawayDatabase,
) -> None:
    with fresh_database() as url:
        config = alembic_config(url)
        command.upgrade(config, "head")
        command.downgrade(config, "base")

        command.upgrade(config, "head")

        assert _schema_diff(url) == []


def test_models_match_migrations(migrated_database: URL) -> None:
    assert _schema_diff(migrated_database) == []


@pytest.mark.parametrize(
    ("table", "enum_check"),
    [
        ("ideas", "ck_ideas_pillar"),
        ("ideas", "ck_ideas_idea_status"),
        ("productions", "ck_productions_production_format"),
        ("productions", "ck_productions_production_state"),
    ],
)
def test_migration_names_enum_check_constraints(
    migrated_database: URL, table: str, enum_check: str
) -> None:
    assert enum_check in _check_constraint_names(migrated_database, table)
