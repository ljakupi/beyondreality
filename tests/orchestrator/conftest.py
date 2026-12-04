"""Orchestrator fixtures: a committed, migrated database and a run setup on fake providers."""

from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brstudio.brand.bible import load_brand_bible
from brstudio.config.gates import load_gates
from brstudio.config.models import load_models
from brstudio.db.engine import create_db_engine, session_factory
from brstudio.orchestrator.runner import RunSetup
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders, fake_providers

REPO = Path(__file__).resolve().parents[2]

type MakeSetup = Callable[[FakeProviders], RunSetup]


@pytest.fixture
async def engine(fresh_database_migrated: URL) -> AsyncIterator[AsyncEngine]:
    """An engine on a database of the test's own, since the runner commits."""
    engine = create_db_engine(fresh_database_migrated.render_as_string(hide_password=False))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Sessions on the test's own database."""
    return session_factory(engine)


@pytest.fixture
def library_root(tmp_path: Path) -> Path:
    return tmp_path / "library"


@pytest.fixture
def new_fakes(library_root: Path) -> Callable[[], FakeProviders]:
    """A fresh set of fakes, as a new `br run` process would build, with empty recorders."""
    return lambda: fake_providers(ResponseCache(library_root / "_cache"))


@pytest.fixture
def make_setup(sessions: async_sessionmaker[AsyncSession], library_root: Path) -> MakeSetup:
    """A run setup on these fakes, the shipped brand bible and the shipped gates.yaml."""
    brand = load_brand_bible(REPO / "brand" / "brand_bible.yaml")
    gates, registry = load_gates(), load_models()
    return lambda fakes: RunSetup(
        sessions,
        library_root,
        fakes.providers(),
        brand,
        gates,
        registry,
        offline=True,
        brand_dir=REPO / "brand",
    )
