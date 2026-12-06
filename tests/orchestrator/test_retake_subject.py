"""`br retake --subject`: a recurring subject's reference still redone, with every shot that
shows it, before the clips (#162)."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.contracts.keyframes import Keyframes
from brstudio.errors import RetakeRefusedError
from brstudio.hashing import sha256_file
from brstudio.orchestrator.retake_subject import (
    estimate_subject_retake,
    plan_subject_retake,
    run_subject_retake,
)
from brstudio.orchestrator.run import run_production, stages_through
from brstudio.orchestrator.runner import RunSetup
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes import FakeProviders
from brstudio.store.productions import production_folder
from tests.orchestrator.conftest import (
    REFERENCED,
    RINGS,
    MakeSetup,
    latest,
    referenced_stills,
)

pytestmark = pytest.mark.integration

RING = "The ring"  # the sample storyboard's one referenced subject: sh1, sh2 and sh4 show it
SHOWING = ("sh1", "sh2", "sh4")


async def _retake_setup(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> tuple[RunSetup, FakeProviders]:
    """The rings stills on the reference-image look, and a setup on fakes the test can read."""
    await referenced_stills(referenced, new_fakes)
    fakes = new_fakes()
    return referenced(fakes), fakes


# --- what it remakes -----------------------------------------------------------------------


async def test_run_subject_retake_replaces_the_subjects_reference_still(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)
    [before] = (await latest(setup, Keyframes)).references

    result = await run_subject_retake(setup, await plan_subject_retake(setup, "rings", RING))

    [after] = (await latest(setup, Keyframes)).references
    assert (after.subject, after.seed) == (RING, 2)
    assert after.still != before.still
    assert after.still == result.reference


async def test_run_subject_retake_remakes_only_the_shots_that_show_the_subject(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)
    before = {s.id: s for s in (await latest(setup, Keyframes)).shots}

    result = await run_subject_retake(setup, await plan_subject_retake(setup, "rings", RING))

    after = {s.id: s for s in (await latest(setup, Keyframes)).shots}
    changed = [shot_id for shot_id in after if after[shot_id] != before[shot_id]]
    assert (changed, list(result.files)) == (list(SHOWING), list(SHOWING))
    assert [after[shot_id].seed for shot_id in SHOWING] == [2, 2, 2]


async def test_run_subject_retake_sends_each_shot_the_new_reference_still(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, fakes = await _retake_setup(referenced, new_fakes)

    plan = await plan_subject_retake(setup, "rings", RING)
    result = await run_subject_retake(setup, plan)

    shots = [r for r in fakes.image.requests if r != plan.reference]
    sent = {sha256_file(request.references[-1]) for request in shots}
    assert (len(shots), sent) == (len(SHOWING), {result.reference.sha256})


async def test_run_subject_retake_saves_one_new_keyframes_version_and_its_files(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)

    result = await run_subject_retake(setup, await plan_subject_retake(setup, "rings", RING))

    folder = production_folder(setup.library_root, result.production)
    files = [result.reference, *result.files.values()]
    assert result.keyframes_version == 2
    assert all((folder / ref.path).is_file() for ref in files)


# --- takes and notes -------------------------------------------------------------------------


async def test_plan_subject_retake_asks_for_the_next_take_of_the_reference_and_each_shot(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)

    plan = await plan_subject_retake(setup, "rings", RING)

    assert (plan.reference_seed, plan.reference.seed) == (2, 2)
    assert dict(plan.seeds) == dict.fromkeys(SHOWING, 2)


async def test_plan_subject_retake_takes_the_reference_seed_asked_for(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)

    plan = await plan_subject_retake(setup, "rings", RING, seed=7)

    assert (plan.reference.seed, dict(plan.seeds)) == (7, dict.fromkeys(SHOWING, 2))


async def test_plan_subject_retake_again_takes_the_take_after_the_last(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)
    await run_subject_retake(setup, await plan_subject_retake(setup, "rings", RING))

    plan = await plan_subject_retake(setup, "rings", RING)

    assert (plan.reference_seed, dict(plan.seeds)) == (3, dict.fromkeys(SHOWING, 3))


async def test_plan_subject_retake_adds_a_note_to_the_reference_prompt_only(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)
    note = "The ring is a thin bright band, edge-on"

    plan = await plan_subject_retake(setup, "rings", RING, notes=(note,))

    assert f"{note}." in plan.reference.prompt
    assert all(note not in request.prompt for request in plan.priced.values())


async def test_plan_subject_retake_ends_a_note_with_one_mark(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)

    plan = await plan_subject_retake(setup, "rings", RING, notes=("Show it edge-on!",))

    assert "Show it edge-on." in plan.reference.prompt
    assert "!." not in plan.reference.prompt


# --- the estimate ----------------------------------------------------------------------------


async def test_estimate_subject_retake_counts_the_reference_and_each_shot_showing_it(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders], library_root: Path
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)
    plan = await plan_subject_retake(setup, "rings", RING)

    planned = estimate_subject_retake(setup.registry, ResponseCache(library_root / "_cache"), plan)

    assert len(planned) == 1 + len(SHOWING)
    assert all(call.cost_usd > 0 for call in planned)


# --- refusals --------------------------------------------------------------------------------


async def test_plan_subject_retake_refuses_a_subject_without_a_saved_reference(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)

    with pytest.raises(RetakeRefusedError, match=r"no reference still for 'The moon'.*The ring"):
        await plan_subject_retake(setup, "rings", "The moon")


async def test_plan_subject_retake_refuses_a_production_without_subject_references(
    make_setup: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    await run_production(make_setup(new_fakes()), RINGS, stages_through("keyframes"))
    setup = make_setup(new_fakes())

    with pytest.raises(RetakeRefusedError, match="has no subject reference stills"):
        await plan_subject_retake(setup, "rings", RING)


async def test_plan_subject_retake_refuses_a_blank_note(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)

    with pytest.raises(RetakeRefusedError, match="a --note is blank"):
        await plan_subject_retake(setup, "rings", RING, notes=("  ",))


async def test_plan_subject_retake_refuses_once_a_later_stage_is_saved(
    referenced: MakeSetup, new_fakes: Callable[[], FakeProviders]
) -> None:
    setup, _ = await _retake_setup(referenced, new_fakes)
    await run_production(setup, replace(RINGS, look=REFERENCED), stages_through("narration"))

    with pytest.raises(RetakeRefusedError, match="only works before the clips"):
        await plan_subject_retake(setup, "rings", RING)
