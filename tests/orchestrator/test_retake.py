"""`plan_retake`, `estimate_retake` and `run_retake`: one shot's still redone before the clips."""

import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.samples import load_sample
from brstudio.contracts.storyboard import Storyboard
from brstudio.contracts.visuals import Visuals
from brstudio.db.models import ArtifactRecord, Asset
from brstudio.db.productions import find_production
from brstudio.errors import RetakeRefusedError, StageInputError
from brstudio.hashing import sha256_file
from brstudio.orchestrator.retake import (
    estimate_retake,
    plan_retake,
    run_retake,
    unnamed_references,
)
from brstudio.orchestrator.run import run_production, stages_through
from brstudio.orchestrator.runner import RunSetup
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders
from brstudio.providers.fakes.common import fake_request_hash
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.higgsfield.image import estimate_cost
from brstudio.stages.shot_prompts import keep_identical
from brstudio.store.artifacts import ArtifactStore
from brstudio.store.productions import NewProduction, production_folder
from tests.orchestrator.conftest import MakeSetup
from tests.stages.conftest import FLAT_LOOK

pytestmark = pytest.mark.integration

# Realism takes no reference images, so the plain retakes need none.
RINGS = NewProduction("What if Earth had rings", 1.5, slug="rings", look="cinematic-realism")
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
    assert board.visual_notes == load_sample(Storyboard).visual_notes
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


# --- a note added to the prompt (#153) ----------------------------------------------------

NOTE = "The band is smooth and nearly straight."


def _ended(prompt: str) -> str:
    """`prompt` as a note follows it: ending its sentence (the sample's prompts have no stop)."""
    return prompt if prompt.endswith(".") else f"{prompt}."


async def test_run_retake_with_a_note_saves_the_shots_prompt_with_it_appended(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    before = await _latest(setup, Storyboard)

    await run_retake(setup, await plan_retake(setup, "rings", ("sh1",), notes=(NOTE,)))

    board = await _latest(setup, Storyboard)
    assert board.shots[0].prompt == f"{_ended(before.shots[0].prompt)} {NOTE}"


async def test_run_retake_with_a_note_saves_new_storyboard_and_keyframes_versions(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    setup = await _stills(make_setup, new_fakes)

    await run_retake(setup, await plan_retake(setup, "rings", ("sh1",), notes=(NOTE,)))

    versions = (await _versions(sessions, "storyboard"), await _versions(sessions, "keyframes"))
    assert versions == ([1, 2], [1, 2])


async def test_run_retake_with_a_note_leaves_the_other_shots_unchanged(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    before = (await _latest(setup, Storyboard), await _latest(setup, Keyframes))

    await run_retake(setup, await plan_retake(setup, "rings", ("sh1",), notes=(NOTE,)))

    after = (await _latest(setup, Storyboard), await _latest(setup, Keyframes))
    assert (after[0].shots[1:], after[1].shots[1:]) == (before[0].shots[1:], before[1].shots[1:])


async def test_plan_retake_asks_for_the_still_with_the_note_in_its_prompt(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    original = (await _latest(setup, Storyboard)).shots[0].prompt

    plan = await plan_retake(setup, "rings", ("sh1",), notes=(NOTE,))

    assert plan.requests["sh1"].prompt.startswith(f"{LEAD_IN} {_ended(original)} {NOTE}")


async def test_plan_retake_joins_several_notes_each_ending_its_sentence(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    original = (await _latest(setup, Storyboard)).shots[0].prompt

    plan = await plan_retake(setup, "rings", ("sh1",), notes=(" no moon ", "The sea is calm!"))

    assert plan.storyboard.shots[0].prompt == f"{_ended(original)} no moon. The sea is calm!"


@pytest.mark.parametrize(
    ("note", "sentence"),
    [
        pytest.param('the sign reads "Exit."', 'the sign reads "Exit."', id="closing-quote"),
        pytest.param("(no moon)", "(no moon).", id="bracket-without-a-stop"),
        pytest.param("then it fades\u2026", "then it fades\u2026", id="ellipsis"),
    ],
)
async def test_plan_retake_ends_a_note_with_one_full_stop_at_most(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders], note: str, sentence: str
) -> None:
    setup = await _stills(make_setup, new_fakes)

    plan = await plan_retake(setup, "rings", ("sh1",), notes=(note,))

    assert plan.storyboard.shots[0].prompt.endswith(f" {sentence}")


async def test_plan_retake_ends_an_unpunctuated_prompt_before_its_note(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)
    await run_retake(setup, await plan_retake(setup, "rings", ("sh1",), prompt="Rings over a bay"))

    plan = await plan_retake(setup, "rings", ("sh1",), notes=(NOTE,))

    assert plan.storyboard.shots[0].prompt == f"Rings over a bay. {NOTE}"


async def test_plan_retake_with_a_note_takes_the_seed_asked_for(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    plan = await plan_retake(setup, "rings", ("sh1",), seed=7, notes=(NOTE,))

    assert (plan.seeds, plan.storyboard_changed) == ({"sh1": 7}, True)


async def test_plan_retake_refuses_a_note_with_a_whole_prompt(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match="use --note or --prompt-file, not both"):
        await plan_retake(setup, "rings", ("sh1",), prompt="Rings over a bay.", notes=(NOTE,))


async def test_plan_retake_refuses_a_note_for_more_than_one_shot(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match="--note edits one shot at a time"):
        await plan_retake(setup, "rings", ("sh1", "sh2"), notes=(NOTE,))


async def test_plan_retake_refuses_a_blank_note(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match="a --note is blank"):
        await plan_retake(setup, "rings", ("sh1",), notes=(NOTE, "  "))


async def test_plan_retake_refuses_a_note_that_takes_the_prompt_past_the_limit(
    make_setup: MakeSetup,
    new_fakes: Callable[[], FakeProviders],
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    setup = await _stills(make_setup, new_fakes)
    words = len((await _latest(setup, Storyboard)).shots[0].prompt.split())
    note = " ".join(["calm"] * (93 - words))

    with pytest.raises(
        RetakeRefusedError, match="with the notes, sh1's prompt runs 93 words, 3 over the 90"
    ):
        await plan_retake(setup, "rings", ("sh1",), notes=(note,))

    assert await _versions(sessions, "storyboard") == [1]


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


# --- extra references (#149) ---------------------------------------------------------------

EXTRA = Path(__file__).resolve().parents[1] / "fixtures" / "media" / "reference_640x360.png"
REFERENCED = "test-referenced"


@pytest.fixture
def referenced(make_setup: MakeSetup, tmp_path: Path) -> Callable[[FakeProviders], RunSetup]:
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


async def _referenced_stills(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> RunSetup:
    production = replace(RINGS, look=REFERENCED)
    await run_production(referenced(new_fakes()), production, stages_through("keyframes"))
    return referenced(new_fakes())


async def test_plan_retake_sends_extra_references_after_the_looks_own(
    referenced: Callable[[FakeProviders], RunSetup],
    new_fakes: Callable[[], FakeProviders],
    tmp_path: Path,
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)

    plan = await plan_retake(setup, "rings", ("sh1",), references=(EXTRA,))
    plain = await plan_retake(setup, "rings", ("sh1",))

    style = tmp_path / "brand" / "looks" / REFERENCED / "style.png"
    assert plan.requests["sh1"].references[:2] == (style, EXTRA)
    assert fake_request_hash(plan.requests["sh1"]) != fake_request_hash(plain.requests["sh1"])
    # The real adapter's request hash covers the extra image too, by its content.
    call = estimate_cost(HiggsfieldConfig(registry=setup.registry), plan.requests["sh1"])
    assert call.inputs["reference_2"] == sha256_file(EXTRA)


async def test_unnamed_references_lists_an_extra_no_prompt_names(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)
    named = "Keep the band's shape exactly as in @image_2: rings over a dark sea."

    plain = await plan_retake(setup, "rings", ("sh1",), references=(EXTRA,))
    edited = await plan_retake(setup, "rings", ("sh1",), prompt=named, references=(EXTRA,))

    assert (unnamed_references(plain, 1), unnamed_references(edited, 1)) == ([2], [])


async def test_unnamed_references_counts_a_reference_a_note_names(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)

    plan = await plan_retake(
        setup,
        "rings",
        ("sh1",),
        notes=("Keep the band's shape as in @image_2",),
        references=(EXTRA,),
    )

    assert unnamed_references(plan, 1) == []


# --- saved subject references (#158) -------------------------------------------------------


async def test_plan_retake_sends_a_shot_its_saved_subject_reference_and_names_it(
    referenced: Callable[[FakeProviders], RunSetup],
    new_fakes: Callable[[], FakeProviders],
    tmp_path: Path,
) -> None:
    # The sample storyboard's ring is in sh1, sh2 and sh4, so the stage made it a reference.
    setup = await _referenced_stills(referenced, new_fakes)
    [ring] = (await _latest(setup, Keyframes)).references

    plan = await plan_retake(setup, "rings", ("sh1",))

    style = tmp_path / "brand" / "looks" / REFERENCED / "style.png"
    still = production_folder(setup.library_root, plan.production) / ring.still.path
    assert plan.requests["sh1"].references == (style, still)
    assert keep_identical("The ring", 2) in plan.requests["sh1"].prompt


async def test_plan_retake_sends_the_saved_subject_reference_after_the_extras(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)

    plan = await plan_retake(setup, "rings", ("sh1",), references=(EXTRA,))

    request = plan.requests["sh1"]
    assert (len(request.references), request.references[1]) == (3, EXTRA)
    assert keep_identical("The ring", 3) in request.prompt
    assert unnamed_references(plan, 1) == [2]


async def test_plan_retake_refuses_a_saved_subject_reference_passed_again(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)
    [ring] = (await _latest(setup, Keyframes)).references
    production = (await plan_retake(setup, "rings", ("sh1",))).production
    again = production_folder(setup.library_root, production) / ring.still.path

    with pytest.raises(RetakeRefusedError, match="the same reference image is sent twice"):
        await plan_retake(setup, "rings", ("sh1",), references=(again,))


async def test_plan_retake_refuses_when_a_saved_subject_reference_is_missing(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)
    [ring] = (await _latest(setup, Keyframes)).references
    production = (await plan_retake(setup, "rings", ("sh1",))).production
    (production_folder(setup.library_root, production) / ring.still.path).unlink()

    with pytest.raises(StageInputError, match="the saved subject reference stills are missing"):
        await plan_retake(setup, "rings", ("sh1",))


async def test_plan_retake_sends_a_shot_without_the_subject_no_reference(
    referenced: Callable[[FakeProviders], RunSetup],
    new_fakes: Callable[[], FakeProviders],
    tmp_path: Path,
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)

    plan = await plan_retake(setup, "rings", ("sh3",))

    style = tmp_path / "brand" / "looks" / REFERENCED / "style.png"
    assert plan.requests["sh3"].references == (style,)


async def test_plan_retake_counts_the_subject_references_against_the_models_limit(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)

    # The look's 1, these 9 and the ring's 1 make 11 for a model that takes 10.
    with pytest.raises(RetakeRefusedError, match="1 subject reference the shot carries"):
        await plan_retake(setup, "rings", ("sh1",), references=(EXTRA,) * 9)


async def test_run_retake_keeps_the_saved_subject_references(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)
    before = (await _latest(setup, Keyframes)).references

    await run_retake(setup, await plan_retake(setup, "rings", ("sh1",)))

    after = await _latest(setup, Keyframes)
    assert (after.references, before != ()) == (before, True)


async def test_plan_retake_refuses_references_on_a_model_without_them(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _stills(make_setup, new_fakes)

    with pytest.raises(RetakeRefusedError, match="takes no reference images"):
        await plan_retake(setup, "rings", ("sh1",), references=(EXTRA,))


async def test_plan_retake_refuses_more_references_than_the_model_takes(
    referenced: Callable[[FakeProviders], RunSetup], new_fakes: Callable[[], FakeProviders]
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)

    with pytest.raises(RetakeRefusedError, match="at most 10 reference images"):
        await plan_retake(setup, "rings", ("sh1",), references=(EXTRA,) * 10)


async def test_plan_retake_refuses_a_missing_reference(
    referenced: Callable[[FakeProviders], RunSetup],
    new_fakes: Callable[[], FakeProviders],
    tmp_path: Path,
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)

    with pytest.raises(RetakeRefusedError, match="reference images not found"):
        await plan_retake(setup, "rings", ("sh1",), references=(tmp_path / "nope.png",))


async def test_plan_retake_refuses_the_same_reference_twice(
    referenced: Callable[[FakeProviders], RunSetup],
    new_fakes: Callable[[], FakeProviders],
    tmp_path: Path,
) -> None:
    setup = await _referenced_stills(referenced, new_fakes)
    style = tmp_path / "brand" / "looks" / REFERENCED / "style.png"

    with pytest.raises(RetakeRefusedError, match="sent twice"):
        await plan_retake(setup, "rings", ("sh1",), references=(style,))
