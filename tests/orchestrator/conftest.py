"""Orchestrator fixtures: a committed, migrated database and a run setup on fake providers."""

import shutil
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brstudio.brand.bible import load_brand_bible
from brstudio.config.gates import load_gates
from brstudio.config.models import load_models
from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.storyboard import Storyboard
from brstudio.db.engine import create_db_engine, session_factory
from brstudio.db.productions import find_production
from brstudio.orchestrator.run import run_production, stages_through
from brstudio.orchestrator.runner import RunSetup
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders, fake_providers
from brstudio.store.artifacts import ArtifactStore
from brstudio.store.productions import NewProduction
from tests.stages.conftest import FLAT_LOOK

REPO = Path(__file__).resolve().parents[2]

type MakeSetup = Callable[[FakeProviders], RunSetup]

# Realism takes no reference images, so the plain retakes need none.
RINGS = NewProduction("What if Earth had rings", 1.5, slug="rings", look="cinematic-realism")
EXTRA = REPO / "tests" / "fixtures" / "media" / "reference_640x360.png"
REFERENCED = "test-referenced"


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


@pytest.fixture
def referenced(make_setup: MakeSetup, tmp_path: Path) -> MakeSetup:
    """A setup whose brand has a look on the reference-image model, with its style frame."""
    brand_dir = tmp_path / "brand"
    (brand_dir / "looks" / REFERENCED).mkdir(parents=True)
    shutil.copy(EXTRA, brand_dir / "looks" / REFERENCED / "style.png")
    look = FLAT_LOOK.model_copy(
        update={
            "references": (f"looks/{REFERENCED}/style.png",),
            "video_model": "higgsfield_video",
        }
    )

    def make(fakes: FakeProviders) -> RunSetup:
        setup = make_setup(fakes)
        brand = setup.brand.model_copy(update={"looks": {**setup.brand.looks, REFERENCED: look}})
        return replace(setup, brand=brand, brand_dir=brand_dir)

    return make


async def referenced_stills(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> RunSetup:
    """The rings production on the reference-image look, stopped after its keyframes (the
    sample's ring gets a reference still), and a setup on fresh fakes to retake with."""
    production = replace(RINGS, look=REFERENCED)
    await run_production(referenced(new_fakes()), production, stages_through("keyframes"))
    return referenced(new_fakes())


async def latest[A: Keyframes | Storyboard](setup: RunSetup, model: type[A]) -> A:
    """The rings production's newest artifact of `model`'s kind."""
    async with setup.sessions() as session:
        production = await find_production(session, "rings")
        assert production is not None
        artifact = await ArtifactStore(session, setup.library_root).load_latest(production, model)
        assert artifact is not None
        return artifact
