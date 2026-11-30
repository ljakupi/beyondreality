"""Alembic environment. Migrations run on a sync psycopg connection; the app itself is async."""

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from brstudio.config.settings import load_settings
from brstudio.db.models import Base
from brstudio.errors import SettingsError
from brstudio.logging import configure_logging


def _database_url() -> str:
    """The URL a caller passed in (tests, `br`), or the app's settings for the `alembic` CLI."""
    if "database_url" in context.config.attributes:
        given = context.config.attributes["database_url"]
        if not isinstance(given, str):
            # Never fall back to settings here: that would migrate the dev database instead.
            raise TypeError(f"database_url must be a str (use alembic_config()), not {type(given)}")
        return given
    try:
        settings = load_settings()
    except SettingsError as error:
        raise SystemExit(f"alembic: {error}") from error
    configure_logging(settings.log_level, settings.log_format)
    return str(settings.database_url)


def _run_offline(url: str) -> None:
    """Emit SQL instead of running it (`alembic upgrade head --sql`)."""
    context.configure(
        url=url,
        target_metadata=Base.metadata,
        literal_binds=True,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_online(url: str) -> None:
    """Run migrations in one transaction on a fresh connection."""
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                compare_type=True,  # autogenerate also catches type and default changes
                compare_server_default=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    _run_offline(_database_url())
else:
    _run_online(_database_url())
