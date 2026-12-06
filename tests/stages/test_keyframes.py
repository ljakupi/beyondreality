from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.storyboard import (
    CameraMove,
    Scene,
    Shot,
    ShotTier,
    Storyboard,
    VisualNote,
)
from brstudio.errors import StageInputError
from brstudio.hashing import sha256_file
from brstudio.providers.base import ImageRequest
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import keyframes
from brstudio.stages.base import Made, StageContext, Upstream
from brstudio.stages.shot_prompts import keep_identical, reference_prompt
from tests.stages.conftest import FLAT, FLAT_LOOK, MakeContext

STYLE = "Cinematic grade, rich contrast, cool shadows, warm highlights, fine 65 mm film grain"
LEAD_IN = "Film still from a large-format science documentary, shot on ARRI Alexa 65:"


def _shot(shot_id: str, prompt: str) -> Shot:
    return Shot(
        id=shot_id,
        line_ids=("h1",),
        duration_s=4.0,
        prompt=prompt,
        negative_prompt="aurora, text",
        camera_move=CameraMove.PUSH_IN,
        atmosphere="dusk",
        motion="Waves roll in; the rings stay still.",
        tier=ShotTier.MOTION,
        subjects=(),
    )


THREE = (_shot("sh1", "Rings at dawn."), _shot("sh2", "Rings at noon."), _shot("sh3", "Dusk."))


def _upstream(*shots: Shot, style: str = STYLE) -> Upstream:
    board = Storyboard(
        schema_version="2.3",
        style=style,
        visual_notes=(),
        scenes=(Scene(id="sc1", description="The sky.", shots=shots),),
    )
    return Upstream().adding(board)


def _context(make_context: MakeContext, **kwargs: object) -> StageContext:
    return make_context("keyframes", upstream=_upstream(*THREE), **kwargs)


async def _run(ctx: StageContext) -> Made[Keyframes]:
    return await keyframes.run(ctx, keyframes.inputs(ctx, ctx.upstream))


# --- run ----------------------------------------------------------------------------------


async def test_keyframes_run_makes_a_still_for_every_shot_in_the_productions_look(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context))

    artifact = Keyframes.model_validate_json(made.artifact.model_dump_json())
    assert (artifact.look, [s.id for s in artifact.shots]) == (
        "cinematic-realism",
        ["sh1", "sh2", "sh3"],
    )
    for entry in artifact.shots:
        assert entry.keyframe.path == f"images/kf-{entry.id}-{entry.keyframe.sha256[:8]}.png"
        assert entry.seed is None


async def test_keyframes_run_hands_over_stills_that_match_the_artifacts_hashes(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context))

    refs = {entry.keyframe.path: entry.keyframe.sha256 for entry in made.artifact.shots}
    assert {named.name: sha256_file(named.media.path) for named in made.media} == refs
    assert {named.model_key for named in made.media} == {"higgsfield_image"}


async def test_keyframes_run_asks_a_1080p_still_opening_with_the_looks_lead_in(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_context(make_context))

    first = fakes.image.requests[0]
    assert (first.model_key, first.width, first.height, first.seed, first.production_id) == (
        "higgsfield_image",
        1920,
        1080,
        None,
        7,
    )
    assert first.prompt == (
        f"{LEAD_IN} Rings at dawn. Atmosphere: dusk. {STYLE}. Must not appear: aurora, text."
    )
    assert first.references == ()


async def test_keyframes_run_gives_every_request_the_looks_references_and_image_model(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    await _run(_context(make_context, look=FLAT))

    assert len(fakes.image.requests) == 3
    for request in fakes.image.requests:
        assert request.model_key == "higgsfield_image_references"
        assert request.references == (brand_dir / "looks" / FLAT / "style.png",)
        assert request.prompt.startswith(f"{FLAT_LOOK.lead_in} ")


async def test_keyframes_run_ends_every_still_with_the_looks_exclusions(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_with_subjects(make_context, *SHORE, look=FLAT))

    ending = ", a photograph."
    assert [r.prompt for r in fakes.image.requests if not r.prompt.endswith(ending)] == []


async def test_keyframes_run_records_the_look_it_was_made_in(make_context: MakeContext) -> None:
    made = await _run(_context(make_context, look=FLAT))

    assert made.artifact.look == FLAT


async def test_keyframes_refuses_a_look_whose_reference_is_missing_before_any_call(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    (brand_dir / "looks" / FLAT / "style.png").unlink()

    with pytest.raises(StageInputError, match="reference images are missing"):
        await keyframes.STAGE.attempt(_context(make_context, look=FLAT))

    assert fakes.image.requests == []


async def test_keyframes_retry_asks_every_shot_for_a_new_take(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    made = await _run(_context(make_context, attempt=2, feedback=("again",)))

    assert [r.seed for r in fakes.image.requests] == [2, 2, 2]
    assert {entry.seed for entry in made.artifact.shots} == {2}


async def test_keyframes_run_twice_makes_identical_requests(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_context(make_context))
    first = list(fakes.image.requests)
    fakes.image.requests.clear()

    await _run(_context(make_context))

    assert fakes.image.requests == first


# --- gate ---------------------------------------------------------------------------------


async def test_keyframes_gate_passes_a_still_for_every_shot(make_context: MakeContext) -> None:
    ctx = _context(make_context)
    made = await _run(ctx)

    result = await keyframes.gate(ctx, made.artifact)

    assert result.passed, result.feedback
    assert result.scores["shots_with_a_still"] == 1.0


async def test_keyframes_gate_fails_stills_that_arent_the_storyboards_shots(
    make_context: MakeContext,
) -> None:
    ctx = _context(make_context)
    made = await _run(ctx)
    two = made.artifact.model_copy(update={"shots": made.artifact.shots[:2]})

    result = await keyframes.gate(replace(ctx), two)

    assert not result.passed
    assert result.feedback == ("The stills aren't the storyboard's shots in order.",)
    assert result.scores["shots_with_a_still"] == pytest.approx(2 / 3)


# --- subject references (#158) ------------------------------------------------------------


def _note(subject: str, *, reference: bool = True) -> VisualNote:
    return VisualNote(
        subject=subject,
        appearance=f"How {subject} really looks.",
        motion="Still.",
        pitfalls="a cartoon",
        reference=reference,
    )


WOMAN, DOG, BOAT = _note("The woman"), _note("The dog"), _note("The boat")


def _listing(shot: Shot, *subjects: str) -> Shot:
    return shot.model_copy(update={"subjects": subjects})


def _with_subjects(
    make_context: MakeContext,
    *shots: Shot,
    notes: tuple[VisualNote, ...] = (WOMAN, DOG, BOAT),
    **kwargs: object,
) -> StageContext:
    board = Storyboard(
        schema_version="2.3",
        style=STYLE,
        visual_notes=notes,
        scenes=(Scene(id="sc1", description="The shore.", shots=shots),),
    )
    return make_context("keyframes", upstream=Upstream().adding(board), **kwargs)


# The woman is in sh1 and sh2, the dog in sh2 alone, the boat in none.
SHORE = (
    _listing(THREE[0], "The woman"),
    _listing(THREE[1], "The dog", "The woman"),
    THREE[2],
)


def _requests_by_prompt(fakes: FakeProviders, opening: str) -> list[ImageRequest]:
    return [r for r in fakes.image.requests if opening in r.prompt]


async def test_keyframes_run_makes_a_reference_still_only_for_each_recurring_subject(
    make_context: MakeContext,
) -> None:
    made = await _run(_with_subjects(make_context, *SHORE, look=FLAT))

    [reference] = made.artifact.references
    assert (reference.subject, reference.seed) == ("The woman", None)
    assert reference.still.path == f"images/ref-the-woman-{reference.still.sha256[:8]}.png"
    named = {n.name: n.media.sha256 for n in made.media}
    assert named[reference.still.path] == reference.still.sha256


async def test_keyframes_run_makes_no_reference_for_a_recurring_subject_that_needs_none(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    # A note without `reference` is held by its words: a reference would fix its pose (#172).
    held_by_words = _note("The woman", reference=False)

    made = await _run(_with_subjects(make_context, *SHORE, notes=(held_by_words,), look=FLAT))

    assert made.artifact.references == ()
    assert _requests_by_prompt(fakes, "The woman: ") == []
    for opening in ("Rings at dawn.", "Rings at noon."):
        [request] = _requests_by_prompt(fakes, opening)
        assert request.references == (brand_dir / "looks" / FLAT / "style.png",)
        assert "Keep the woman identical" not in request.prompt


async def test_keyframes_run_asks_a_reference_still_of_the_subject_alone_in_the_look(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    await _run(_with_subjects(make_context, *SHORE, look=FLAT))

    [request] = _requests_by_prompt(fakes, "The woman: ")
    assert request.prompt == reference_prompt(
        WOMAN, lead_in=FLAT_LOOK.lead_in, style=STYLE, avoid=FLAT_LOOK.avoid
    )
    assert request.references == (brand_dir / "looks" / FLAT / "style.png",)
    assert (request.model_key, request.width, request.height) == (
        FLAT_LOOK.image_model,
        1920,
        1080,
    )


async def test_keyframes_run_sends_a_shot_its_subjects_reference_and_names_it(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    made = await _run(_with_subjects(make_context, *SHORE, look=FLAT))

    still = next(n.media.path for n in made.media if n.name.startswith("images/ref-"))
    for opening in ("Rings at dawn.", "Rings at noon."):
        [request] = _requests_by_prompt(fakes, opening)
        assert request.references == (brand_dir / "looks" / FLAT / "style.png", still)
        assert f"{opening} {keep_identical('The woman', 2)} Atmosphere:" in request.prompt


async def test_keyframes_run_sends_a_shot_without_a_recurring_subject_no_reference(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    await _run(_with_subjects(make_context, *SHORE, look=FLAT))

    [request] = _requests_by_prompt(fakes, "Dusk.")
    assert request.references == (brand_dir / "looks" / FLAT / "style.png",)
    assert "@image_2" not in request.prompt


async def test_keyframes_run_makes_no_references_on_a_look_without_reference_images(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    made = await _run(_with_subjects(make_context, *SHORE))

    assert made.artifact.references == ()
    assert len(fakes.image.requests) == len(SHORE)
    assert all(r.references == () and "Keep " not in r.prompt for r in fakes.image.requests)


def _taking_at_most(ctx: StageContext, model_key: str, most: int) -> StageContext:
    """`ctx` with `model_key` taking at most `most` reference images."""
    spec = ctx.registry.get(model_key)
    limits = spec.limits.model_copy(update={"max_images": most})
    models = {**ctx.registry.models, model_key: spec.model_copy(update={"limits": limits})}
    return replace(ctx, registry=ctx.registry.model_copy(update={"models": models}))


async def test_keyframes_run_sends_the_subject_references_that_fit_in_notes_order(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    # Both shots show the woman and the dog; the model takes two images, the look's and one more.
    both = (_listing(THREE[0], "The dog", "The woman"), _listing(THREE[1], "The woman", "The dog"))
    ctx = _with_subjects(make_context, *both, look=FLAT)

    made = await _run(_taking_at_most(ctx, FLAT_LOOK.image_model, 2))

    # No still has room for the dog, so no reference is made (or paid for) for it.
    assert [r.subject for r in made.artifact.references] == ["The woman"]
    woman = next(n.media.path for n in made.media if n.name.startswith("images/ref-the-woman-"))
    for opening in ("Rings at dawn.", "Rings at noon."):
        [request] = _requests_by_prompt(fakes, opening)
        assert request.references == (brand_dir / "looks" / FLAT / "style.png", woman)
        assert keep_identical("The woman", 2) in request.prompt
        assert "The dog identical" not in request.prompt


async def test_keyframes_retry_asks_the_references_for_a_new_take_too(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = _with_subjects(make_context, *SHORE, look=FLAT, attempt=2, feedback=("again",))

    made = await _run(ctx)

    assert [r.seed for r in made.artifact.references] == [2]
    assert {r.seed for r in fakes.image.requests} == {2}
