"""`plan_retake`, `estimate_retake` and `run_retake`: one shot's still redone before the clips."""

from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.visuals import Visuals
from brstudio.db.models import ArtifactRecord, Asset
from brstudio.db.productions import find_production
from brstudio.errors import RetakeRefusedError
from brstudio.orchestrator.retake import estimate_retake, plan_retake, run_retake
from brstudio.orchestrator.run import run_production, stages_through
from brstudio.orchestrator.runner import RunSetup
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders
from brstudio.store.artifacts import ArtifactStore
from brstudio.store.productions import NewProduction
from tests.orchestrator.conftest import MakeSetup

pytestmark = pytest.mark.integration

RINGS = NewProduction("What if Earth had rings", 1.5, slug="rings")
LEAD_IN = "Film still from a large-format science documentary, shot on ARRI Alexa 65:"


async def _stills(make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]) -> RunSetup:
    """A production stopped after its keyframes, and a setup on fresh fakes to retake with."""
    await run_production(make_setup(new_fakes()), RINGS, stages_through("keyframes"))
    return make_setup(new_fakes())


async def _latest[A: Keyframes | Storyboard](setup: RunSetup, model: type[A]) -> A:
    async with setup.sessions() as session:
        production = await find_production(session, "rings")
        assert production is not None
        artifact = await ArtifactStore(session, setup.library_root).load_latest(production, model)
        assert artifact is not None
        return artifact


async def _versions(sessions: async_sessionmaker[AsyncSession], kind: str) -> list[int]:
    async with sessions() as session:
        rows = await session.scalars(
            select(ArtifactRecord.version).where(ArtifactRecord.kind == kind)
        )
        return sorted(rows.all())


# --- a new take ------------------------------------------------------------------------


async def test_run_retake_replaces_only_the_named_shots_still(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    setup = await _stills(make_setup, new_fakes)
    before = await _latest(setup, Keyframes)

    result = await run_retake(setup, await plan_retake(setup, "rings", ("sh1",)))

    after = await _latest(setup, Keyframes)
    assert await _versions(sessions, "keyframes") == [1, 2]
    assert result.keyframes_version == 2
    first, *rest = after.shots
    assert (first.id, first.seed) == ("sh1", 2)
    assert first.keyframe != before.shots[0].keyframe
    assert tuple(rest) == before.shots[1:]
    async with sessions() as session:
        paths = set((await session.scalars(select(Asset.path))).all())
    assert first.keyframe.path in paths


async def test_run_retake_asks_the_looks_image_model_for_the_next_take(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    fakes = new_fakes()
    retake_setup = make_setup(fakes)

    plan = await plan_retake(retake_setup, "rings", ("sh1",))
    await run_retake(retake_setup, plan)

    (request,) = fakes.image.requests
    assert (request.model_key, request.seed) == ("higgsfield_image", 2)
    assert request.prompt.startswith(LEAD_IN)
    assert request.production_id == plan.production.id
    assert setup.library_root == retake_setup.library_root


async def test_run_retake_again_takes_the_take_after_the_last(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    await run_retake(setup, await plan_retake(setup, "rings", ("sh1",)))

    plan = await plan_retake(setup, "rings", ("sh1",))

    assert plan.seeds == {"sh1": 3}


async def test_plan_retake_never_repeats_a_take_after_going_back_with_seed(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    for seed in (None, None, 2):  # takes 2, 3, then 2 again
        await run_retake(setup, await plan_retake(setup, "rings", ("sh1",), seed=seed))

    plan = await plan_retake(setup, "rings", ("sh1",))

    assert plan.seeds == {"sh1": 4}


async def test_plan_retake_asks_once_for_a_shot_named_twice(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    plan = await plan_retake(setup, "rings", ("sh1", "sh1"))

    assert list(plan.requests) == ["sh1"]


async def test_plan_retake_takes_the_seed_asked_for(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    plan = await plan_retake(setup, "rings", ("sh1", "sh2"), seed=7)

    assert plan.seeds == {"sh1": 7, "sh2": 7}


# --- an edited prompt ---------------------------------------------------------------------


async def test_run_retake_with_a_prompt_saves_a_storyboard_with_it_and_a_still_from_it(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    setup = await _stills(make_setup, new_fakes)
    prompt = "A broad band of ice and rock arches across the night sky, highest at the centre."
    fakes = new_fakes()
    retake_setup = make_setup(fakes)

    result = await run_retake(
        retake_setup, await plan_retake(retake_setup, "rings", ("sh1",), prompt=prompt)
    )

    board = await _latest(setup, Storyboard)
    assert board.shots[0].prompt == prompt
    assert await _versions(sessions, "storyboard") == [1, 2]
    assert result.storyboard_version == 2
    (request,) = fakes.image.requests
    assert request.prompt.startswith(f"{LEAD_IN} {prompt}")


@pytest.mark.parametrize(
    ("prompt", "problem"),
    [
        pytest.param(" ".join(["word"] * 91), "runs 91 words", id="over-the-word-limit"),
        pytest.param(f"{LEAD_IN} rings over a bay.", "repeats the lead-in", id="repeats-lead-in"),
    ],
)
async def test_plan_retake_refuses_a_prompt_the_storyboard_checks_refuse(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], prompt: str, problem: str
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match=problem):
        await plan_retake(setup, "rings", ("sh1",), prompt=prompt)


async def test_plan_retake_refuses_a_blank_prompt_before_saving_anything(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match="the edited prompt for sh1 isn't usable"):
        await plan_retake(setup, "rings", ("sh1",), prompt="   ")

    assert await _versions(sessions, "storyboard") == [1]


async def test_plan_retake_refuses_a_prompt_for_more_than_one_shot(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match="one shot at a time"):
        await plan_retake(setup, "rings", ("sh1", "sh2"), prompt="Rings over a bay.")


# --- refused ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slug", "shots", "problem"),
    [
        pytest.param("nope", ("sh1",), "no production with slug 'nope'", id="unknown-slug"),
        pytest.param("rings", ("sh9",), "no shot sh9; its shots are sh1, sh2", id="unknown-shot"),
    ],
)
async def test_plan_retake_refuses_an_unknown_production_or_shot(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    slug: str,
    shots: tuple[str, ...],
    problem: str,
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match=problem):
        await plan_retake(setup, slug, shots)


async def test_plan_retake_refuses_a_production_without_stills(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = make_setup(new_fakes())
    await run_production(setup, RINGS, stages_through("storyboard"))

    with pytest.raises(RetakeRefusedError, match="has no stills yet"):
        await plan_retake(setup, "rings", ("sh1",))


async def test_plan_retake_refuses_once_a_later_stage_is_saved(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    fakes = new_fakes()
    setup = make_setup(fakes)
    await run_production(setup, RINGS, stages_through("narration"))

    with pytest.raises(RetakeRefusedError, match="already has narration") as caught:
        await plan_retake(setup, "rings", ("sh1",))

    assert "built on the old stills" in str(caught.value)


# --- the estimate and the run after it ---------------------------------------------------


async def test_estimate_retake_prices_each_still_on_the_looks_image_model(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    setup = await _stills(make_setup, new_fakes)
    plan = await plan_retake(setup, "rings", ("sh1", "sh2"))

    planned = estimate_retake(setup.registry, ResponseCache(library_root / "_cache"), plan)

    price = setup.registry.get("higgsfield_image").prices
    assert [call.cost_usd for call in planned] == [next(iter(price.values()))] * 2


async def test_run_production_after_a_retake_makes_the_clips_from_the_new_still(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    await run_retake(setup, await plan_retake(setup, "rings", ("sh1",)))
    retaken = (await _latest(setup, Keyframes)).shots[0].keyframe

    report = await run_production(make_setup(new_fakes()), RINGS)

    visuals = next(o.artifact for o in report.outcomes if isinstance(o.artifact, Visuals))
    assert visuals.shots[0].keyframe == retaken
