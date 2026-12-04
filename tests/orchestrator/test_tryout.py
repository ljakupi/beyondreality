"""`run_try` and `estimate_try`: one still or clip through the providers, under a try production."""

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.config.models import PriceUnit, load_models
from brstudio.db.models import Asset, Production
from brstudio.errors import LibraryError, UnusableInputError, UnusableModelError
from brstudio.hashing import sha256_file
from brstudio.orchestrator.tryout import TrySetup, estimate_try, run_try
from brstudio.providers.base import ImageRequest, VideoRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.call_ledger import PostgresCallLedger
from brstudio.providers.fakes import FakeProviders
from brstudio.providers.pipeline import CallPipeline
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.higgsfield.harness import PNG_1X1, Harness, Vendor, accepted, file
from tests.providers.higgsfield.harness import image_done as higgsfield_image_done

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
REFERENCE = REPO / "tests" / "fixtures" / "media" / "reference_640x360.png"
PROMPT = "Flat vector illustration of Earth with a thin ring, soft gradients."


def _still(**changes: object) -> ImageRequest:
    request = ImageRequest("higgsfield_image", PROMPT, 1920, 1080)
    return replace(request, **changes)  # type: ignore[arg-type]


def _clip(keyframe: Path, **changes: object) -> VideoRequest:
    request = VideoRequest("higgsfield_video", "The ring turns slowly.", 5.0, keyframe=keyframe)
    return replace(request, **changes)  # type: ignore[arg-type]


def _setup(
    sessions: async_sessionmaker[AsyncSession], library_root: Path, fakes: FakeProviders
) -> TrySetup:
    return TrySetup(sessions, library_root, fakes.providers(), load_models())


async def _assets(sessions: async_sessionmaker[AsyncSession]) -> list[tuple[str, str]]:
    async with sessions() as session:
        rows = await session.scalars(select(Asset).order_by(Asset.id))
        return [(a.path, a.sha256) for a in rows]


async def test_run_try_makes_a_still_under_a_new_try_production(
    sessions: async_sessionmaker[AsyncSession],
    library_root: Path,
    new_fakes: Callable[[], FakeProviders],
) -> None:
    fakes = new_fakes()

    result = await run_try(_setup(sessions, library_root, fakes), _still(), budget=Decimal(5))

    (request,) = fakes.image.requests
    production = result.production
    assert (production.slug, production.budget_usd) == ("try", Decimal(5))
    assert request.production_id == production.id
    assert result.name == f"images/try-{result.media.sha256[:8]}.png"
    assert result.path == library_root / f"{production.folder_number:04d}-try" / result.name
    assert sha256_file(result.path) == result.media.sha256
    assert await _assets(sessions) == [(result.name, result.media.sha256)]


async def test_run_try_makes_a_clip_from_a_keyframe(
    sessions: async_sessionmaker[AsyncSession],
    library_root: Path,
    new_fakes: Callable[[], FakeProviders],
) -> None:
    fakes = new_fakes()

    result = await run_try(_setup(sessions, library_root, fakes), _clip(REFERENCE), slug="shoot")

    (request,) = fakes.video.requests
    assert (request.production_id, request.keyframe) == (result.production.id, REFERENCE)
    assert result.name == f"video/try-{result.media.sha256[:8]}.mp4"
    assert sha256_file(result.path) == result.media.sha256


async def test_run_try_reuses_the_production_and_changes_its_budget(
    sessions: async_sessionmaker[AsyncSession],
    library_root: Path,
    new_fakes: Callable[[], FakeProviders],
) -> None:
    first = await run_try(_setup(sessions, library_root, new_fakes()), _still())

    again = await run_try(
        _setup(sessions, library_root, new_fakes()), _still(seed=2), budget=Decimal(9)
    )

    assert again.production.id == first.production.id
    async with sessions() as session:
        budgets = (await session.scalars(select(Production.budget_usd))).all()
    assert budgets == [Decimal(9)]


async def test_run_try_records_the_call_under_the_try_production(
    sessions: async_sessionmaker[AsyncSession],
    library_root: Path,
    new_fakes: Callable[[], FakeProviders],
    tmp_path: Path,
    fake_keyring: InMemoryKeyring,
) -> None:
    # The real Higgsfield adapter on a scripted vendor, recording into the Postgres ledger.
    harness = Harness(tmp_path, fake_keyring)
    harness.pipeline = CallPipeline(
        cache=ResponseCache(library_root / "_cache"),
        ledger=PostgresCallLedger(sessions),
        clock=harness.clock,
    )
    image = harness.image(Vendor(accepted(), higgsfield_image_done(), file(PNG_1X1)).transport())
    providers = replace(new_fakes().providers(), image=image)
    setup = TrySetup(sessions, library_root, providers, harness.config.registry)

    result = await run_try(setup, _still())

    assert (result.before.calls, result.after.calls) == (0, 1)
    assert result.cost_usd > 0
    assert result.path.read_bytes() == PNG_1X1


async def test_run_try_refuses_a_budget_below_the_productions_spend(
    sessions: async_sessionmaker[AsyncSession],
    library_root: Path,
    new_fakes: Callable[[], FakeProviders],
    tmp_path: Path,
    fake_keyring: InMemoryKeyring,
) -> None:
    harness = Harness(tmp_path, fake_keyring)
    harness.pipeline = CallPipeline(
        cache=ResponseCache(library_root / "_cache"),
        ledger=PostgresCallLedger(sessions),
        clock=harness.clock,
    )
    image = harness.image(Vendor(accepted(), higgsfield_image_done(), file(PNG_1X1)).transport())
    setup = TrySetup(
        sessions,
        library_root,
        replace(new_fakes().providers(), image=image),
        harness.config.registry,
    )
    await run_try(setup, _still())

    with pytest.raises(LibraryError, match="is already spent"):
        await run_try(setup, _still(seed=2), budget=Decimal(0))


# --- estimate_try ------------------------------------------------------------------------


def test_estimate_try_prices_a_still_on_its_model(tmp_path: Path) -> None:
    registry = load_models()

    planned = estimate_try(registry, ResponseCache(tmp_path / "_cache"), _still())

    assert planned.cost_usd == registry.get("higgsfield_image").prices[PriceUnit.IMAGE]
    assert not planned.cached


def test_estimate_try_prices_a_clip_by_its_seconds(tmp_path: Path) -> None:
    registry = load_models()
    request = _clip(REFERENCE, model_key="higgsfield_video_seedance", duration_s=5.0)

    planned = estimate_try(registry, ResponseCache(tmp_path / "_cache"), request)

    per_second = registry.get("higgsfield_video_seedance").prices[PriceUnit.VIDEO_SECOND]
    assert planned.cost_usd == per_second * 5


@pytest.mark.parametrize(
    ("request_", "error", "problem"),
    [
        pytest.param(
            _still(references=(REFERENCE,)),
            UnusableInputError,
            "takes no reference images",
            id="reference-on-a-model-without-references",
        ),
        pytest.param(
            _still(model_key="higgsfield_image_references", references=(Path("missing.png"),)),
            UnusableInputError,
            "can't read the reference image 1",
            id="missing-reference",
        ),
        pytest.param(
            _clip(REFERENCE, model_key="higgsfield_video_seedance", end_frame=Path("missing.png")),
            UnusableInputError,
            "can't read the end frame",
            id="missing-end-frame",
        ),
        pytest.param(
            _clip(REFERENCE, model_key="higgsfield_image"),
            UnusableModelError,
            "higgsfield_image",
            id="image-model-for-a-clip",
        ),
    ],
)
def test_estimate_try_refuses_a_request_the_adapter_would_refuse(
    tmp_path: Path, request_: ImageRequest | VideoRequest, error: type[Exception], problem: str
) -> None:
    with pytest.raises(error, match=problem):
        estimate_try(load_models(), ResponseCache(tmp_path / "_cache"), request_)
