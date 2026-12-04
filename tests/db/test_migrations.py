from decimal import Decimal

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import URL, create_engine, inspect, text
from sqlalchemy.pool import NullPool

from brstudio.db.migrate import alembic_config
from brstudio.db.models import Base
from tests.db_fixtures import ThrowawayDatabase

pytestmark = pytest.mark.integration

APP_TABLES = {"ideas", "productions", "provider_calls", "licences", "artifacts", "assets"}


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
        ("productions", "ck_productions_look_name"),
        ("provider_calls", "ck_provider_calls_provider_name"),
        ("provider_calls", "ck_provider_calls_provider_call_status"),
        ("provider_calls", "ck_provider_calls_cost_source"),
        ("licences", "ck_licences_provider_name"),
        ("assets", "ck_assets_media_kind"),
        ("assets", "ck_assets_provider_name"),
    ],
)
def test_migration_names_enum_check_constraints(
    migrated_database: URL, table: str, enum_check: str
) -> None:
    assert enum_check in _check_constraint_names(migrated_database, table)


def test_downgrade_from_ledger_carries_spending_back_to_productions(
    fresh_database: ThrowawayDatabase,
) -> None:
    with fresh_database() as url:
        config = alembic_config(url)
        command.upgrade(config, "head")
        engine = create_engine(url, poolclass=NullPool)
        try:
            with engine.begin() as connection:
                production_id = connection.execute(
                    text(
                        "INSERT INTO productions (slug, title, target_minutes) "
                        "VALUES ('rings', 'Rings', 1.5) RETURNING id"
                    )
                ).scalar_one()
                for cost in ("0.2500", "1.0001"):
                    connection.execute(
                        text(
                            "INSERT INTO provider_calls (production_id, provider, model, "
                            "request_hash, status, cost_usd, cost_source) VALUES (:p, 'openai', "
                            "'m', :h, 'succeeded', :c, 'reported')"
                        ),
                        {"p": production_id, "h": "b" * 64, "c": cost},
                    )

            command.downgrade(config, "c1b5fa3a11c5")

            with engine.connect() as connection:
                spent = connection.execute(text("SELECT spent_usd FROM productions")).scalar_one()
        finally:
            engine.dispose()

        assert spent == Decimal("1.2501")


def test_backfill_gives_productions_with_a_folder_the_realism_look(
    fresh_database: ThrowawayDatabase,
) -> None:
    with fresh_database() as url:
        config = alembic_config(url)
        command.upgrade(config, "f4428378d395")  # the look column, before its backfill
        engine = create_engine(url, poolclass=NullPool)
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO productions (slug, title, target_minutes, folder_number) "
                        "VALUES ('rings', 'Rings', 0.5, 1), ('smoke', 'Smoke', 0.5, NULL)"
                    )
                )

            command.upgrade(config, "head")

            with engine.connect() as connection:
                rows = connection.execute(text("SELECT slug, look FROM productions")).all()
                looks = {str(slug): look for slug, look in rows}
        finally:
            engine.dispose()

        assert looks == {"rings": "cinematic-realism", "smoke": None}
