"""Run Alembic from code (tests, later `br doctor`) against an explicit database URL."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import URL

MIGRATIONS_DIR = Path(__file__).with_name("migrations")


def alembic_config(database_url: str | URL) -> Config:
    """An Alembic config for this project's migrations, pointed at `database_url`."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    url = database_url if isinstance(database_url, str) else database_url.render_as_string(False)
    config.attributes["database_url"] = url
    return config
