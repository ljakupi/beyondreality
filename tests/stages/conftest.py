"""Stage test fixtures: fake providers and a context to run a stage in, all offline."""

import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.brand.bible import load_brand_bible
from brstudio.config.gates import load_gates
from brstudio.config.models import load_models
from brstudio.contracts.base import Artifact
from brstudio.contracts.brand import BrandBible, FilmLook, LookMotion
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders, fake_providers
from brstudio.stages.base import ProductionBrief, StageContext, Upstream

REPO = Path(__file__).resolve().parents[2]
RINGS = ProductionBrief(
    id=7,
    slug="what-if-earth-had-rings",
    title="What if Earth had rings",
    target_minutes=1.5,
    folder=Path("library/0007-what-if-earth-had-rings"),
)

# A look like #140's illustrated ones: a reference image, animated motion and the other models.
FLAT = "test-flat"
FLAT_LOOK = FilmLook(
    style="Flat vector shapes, soft gradients and glows, in the style of @image_1",
    lead_in="Flat vector illustration for a science explainer, like @image_1:",
    references=(f"looks/{FLAT}/style.png",),
    motion=LookMotion.ANIMATED,
    image_model="higgsfield_image_references",
    video_model="higgsfield_video_seedance",
    avoid="a photograph",
)
REFERENCE_IMAGE = REPO / "tests" / "fixtures" / "media" / "reference_640x360.png"

type MakeContext = Callable[..., StageContext]


@pytest.fixture
def brand() -> BrandBible:
    """The shipped brand bible with the test look added beside its own, defaulting to realism
    (no reference images), so stage tests don't depend on the channel's chosen look."""
    shipped = load_brand_bible(REPO / "brand" / "brand_bible.yaml")
    return shipped.model_copy(
        update={"looks": {**shipped.looks, FLAT: FLAT_LOOK}, "default_look": "cinematic-realism"}
    )


@pytest.fixture
def brand_dir(tmp_path: Path) -> Path:
    """A brand folder holding the test look's reference image."""
    folder = tmp_path / "brand"
    (folder / "looks" / FLAT).mkdir(parents=True)
    shutil.copy(REFERENCE_IMAGE, folder / "looks" / FLAT / "style.png")
    return folder


@pytest.fixture
def fakes(tmp_path: Path) -> FakeProviders:
    return fake_providers(ResponseCache(tmp_path / "_cache"))


@pytest.fixture
def make_context(fakes: FakeProviders, brand: BrandBible, brand_dir: Path) -> MakeContext:
    """A context for `stage` with its shipped gates.yaml entry, at a given attempt, in a look
    (None: the bible's default)."""
    gates, registry = load_gates(), load_models()

    def make(  # noqa: PLR0913  (the stage, then keyword-only parts of its context)
        stage: str = "script",
        *,
        attempt: int = 1,
        feedback: tuple[str, ...] = (),
        upstream: Upstream | None = None,
        previous: Artifact | None = None,
        look: str | None = None,
    ) -> StageContext:
        return StageContext(
            production=replace(RINGS, look=look),
            stage=stage,
            providers=fakes.providers(),
            brand=brand,
            gate=gates.stage(stage),
            registry=registry,
            upstream=upstream or Upstream(),
            attempt=attempt,
            feedback=feedback,
            previous=previous,
            brand_dir=brand_dir,
        )

    return make
