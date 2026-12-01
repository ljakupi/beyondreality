"""Stage test fixtures: fake providers and a context to run a stage in, all offline."""

from collections.abc import Callable
from pathlib import Path

import pytest

from brstudio.brand.bible import load_brand_bible
from brstudio.config.gates import load_gates
from brstudio.config.models import load_models
from brstudio.contracts.base import Artifact
from brstudio.contracts.brand import BrandBible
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

type MakeContext = Callable[..., StageContext]


@pytest.fixture
def brand() -> BrandBible:
    return load_brand_bible(REPO / "brand" / "brand_bible.yaml")


@pytest.fixture
def fakes(tmp_path: Path) -> FakeProviders:
    return fake_providers(ResponseCache(tmp_path / "_cache"))


@pytest.fixture
def make_context(fakes: FakeProviders, brand: BrandBible) -> MakeContext:
    """A context for `stage` with its shipped gates.yaml entry, at a given attempt."""
    gates, registry = load_gates(), load_models()

    def make(
        stage: str = "script",
        *,
        attempt: int = 1,
        feedback: tuple[str, ...] = (),
        upstream: Upstream | None = None,
        previous: Artifact | None = None,
    ) -> StageContext:
        return StageContext(
            production=RINGS,
            stage=stage,
            providers=fakes.providers(),
            brand=brand,
            gate=gates.stage(stage),
            registry=registry,
            upstream=upstream or Upstream(),
            attempt=attempt,
            feedback=feedback,
            previous=previous,
        )

    return make
