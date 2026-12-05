from brstudio.contracts.storyboard import CameraMove, Shot, ShotTier
from brstudio.stages.shot_prompts import keyframe_prompt

LEAD_IN = "Film still from a large-format science documentary, shot on ARRI Alexa 65:"
STYLE = "Kodak Portra 400 look, natural colour, fine grain"


def _shot(prompt: str, negative_prompt: str | None = None) -> Shot:
    return Shot(
        id="sh1",
        line_ids=("h1",),
        duration_s=4.0,
        prompt=prompt,
        negative_prompt=negative_prompt,
        camera_move=CameraMove.STATIC,
        atmosphere="dusk",
        motion="Nothing moves.",
        tier=ShotTier.STILL,
        subjects=(),
    )


def test_keyframe_prompt_opens_with_the_lead_in_then_adds_atmosphere_style_and_exclusions() -> None:
    prompt = keyframe_prompt(
        _shot("A beach at dusk.", "aurora, text"), lead_in=f"  {LEAD_IN} ", style=STYLE
    )

    assert prompt == (
        f"{LEAD_IN} A beach at dusk. Atmosphere: dusk. "
        "Kodak Portra 400 look, natural colour, fine grain. Must not appear: aurora, text."
    )


def test_keyframe_prompt_leaves_out_the_exclusions_when_a_shot_names_none() -> None:
    prompt = keyframe_prompt(_shot("A beach."), lead_in=LEAD_IN, style=STYLE)

    assert "Must not appear" not in prompt
