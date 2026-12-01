"""Stage test fixtures: fake providers and a context to run a stage in, all offline."""

from collections.abc import Callable
from pathlib import Path

import pytest

from brstudio.brand.bible import load_brand_bible
from brstudio.config.gates import Autonomy, StageGate
from brstudio.contracts.brand import BrandBible
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders, fake_providers
from brstudio.stages.base import ProductionBrief, StageContext

REPO = Path(__file__).resolve().parents[2]
RINGS = ProductionBrief(
    id=7, slug="what-if-earth-had-rings", title="What if Earth had rings", target_minutes=1.5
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
    """A context for `stage` at a given attempt, with the last gate's feedback."""

    def make(
        stage: str = "script", *, attempt: int = 1, feedback: tuple[str, ...] = ()
    ) -> StageContext:
        return StageContext(
            production=RINGS,
            stage=stage,
            providers=fakes.providers(),
            brand=brand,
            gate=StageGate(autonomy=Autonomy.L2, max_attempts=3),
            attempt=attempt,
            feedback=feedback,
        )

    return make
