import pytest
from alembic import command

from brstudio.db.migrate import alembic_config


def test_migration_env_rejects_a_database_url_that_is_not_a_string() -> None:
    config = alembic_config("postgresql+psycopg://localhost:5432/unused")
    config.attributes["database_url"] = object()

    with pytest.raises(TypeError, match="database_url"):
        command.upgrade(config, "head", sql=True)
