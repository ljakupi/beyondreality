from dataclasses import replace
from pathlib import Path

import pytest

from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.storyboard import CameraMove, Scene, Shot, ShotTier, Storyboard
from brstudio.errors import StageInputError
from brstudio.hashing import sha256_file
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import keyframes
from brstudio.stages.base import Made, StageContext, Upstream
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
        schema_version="2.2",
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
