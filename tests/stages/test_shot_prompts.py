from brstudio.contracts.storyboard import CameraMove, Shot, ShotTier, VisualNote
from brstudio.stages.shot_prompts import keep_identical, keyframe_prompt, reference_prompt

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


# The look's own exclusions (#157): a painted look rules out a photograph in every still.
AVOID = "a photograph, photorealistic rendering"


def test_keyframe_prompt_adds_the_looks_exclusions_after_the_shots() -> None:
    prompt = keyframe_prompt(
        _shot("A beach.", "aurora, text"), lead_in=LEAD_IN, style=STYLE, avoid=f" {AVOID}. "
    )

    assert prompt.endswith("Must not appear: aurora, text, a photograph, photorealistic rendering.")


def test_keyframe_prompt_gives_the_looks_exclusions_when_the_shot_names_none() -> None:
    prompt = keyframe_prompt(_shot("A beach."), lead_in=LEAD_IN, style=STYLE, avoid=AVOID)

    assert prompt.endswith(f"{STYLE}. Must not appear: a photograph, photorealistic rendering.")


def test_keep_identical_limits_a_subject_to_what_the_shot_describes() -> None:
    sentence = keep_identical("The walker", 2)

    assert (
        "Show only as much of the walker as this shot describes, "
        "and nothing more of the walker anywhere else in the frame."
    ) in sentence


def test_keep_identical_follows_the_shots_own_framing() -> None:
    sentence = keep_identical("The leaf", 3)

    assert sentence.endswith(
        "Follow this shot's own angle, pose, position and framing, not those of @image_3."
    )


def test_keyframe_prompt_names_each_subjects_reference_image_after_what_the_shot_shows() -> None:
    prompt = keyframe_prompt(
        _shot("A woman on a beach."),
        lead_in=LEAD_IN,
        style=STYLE,
        keep=(("The woman", 2), ("The dog", 3)),
    )

    assert prompt == (
        f"{LEAD_IN} A woman on a beach. "
        "Keep the woman identical to @image_2: the same shape, proportions, colours, markings, "
        "and any face, hair or clothing. Show only as much of the woman as this shot describes, "
        "and nothing more of the woman anywhere else in the frame. "
        "Follow this shot's own angle, pose, position and framing, not those of @image_2. "
        "Keep the dog identical to @image_3: the same shape, proportions, colours, markings, "
        "and any face, hair or clothing. Show only as much of the dog as this shot describes, "
        "and nothing more of the dog anywhere else in the frame. "
        "Follow this shot's own angle, pose, position and framing, not those of @image_3. "
        f"Atmosphere: dusk. {STYLE}."
    )


NOTE = VisualNote(
    subject="The woman",
    appearance="Tall, olive-green skin across her face and forearms, a cream linen shirt.",
    motion="Walks slowly.",
    pitfalls="ordinary skin, a grey shirt",
)


def test_reference_prompt_shows_the_subject_once_in_the_look_and_style() -> None:
    prompt = reference_prompt(NOTE, lead_in=f" {LEAD_IN} ", style=STYLE)

    assert prompt == (
        f"{LEAD_IN} The woman: Tall, olive-green skin across her face and forearms, a cream linen "
        "shirt. Shown once, whole and centred, a single instance in a three-quarter view against "
        "a plain, softly lit neutral backdrop, nothing else in the frame. "
        f"{STYLE}. Must not appear: a second copy, twin or repeat of the subject, ordinary skin, "
        "a grey shirt."
    )


def test_reference_prompt_adds_the_looks_exclusions_last() -> None:
    prompt = reference_prompt(NOTE, lead_in=LEAD_IN, style=STYLE, avoid=AVOID)

    assert prompt.endswith(
        "repeat of the subject, ordinary skin, a grey shirt, a photograph, photorealistic "
        "rendering."
    )


def test_keyframe_prompt_joins_exclusions_ending_in_a_comma_cleanly() -> None:
    prompt = keyframe_prompt(
        _shot("A beach.", "aurora,"), lead_in=LEAD_IN, style=STYLE, avoid=AVOID
    )

    assert prompt.endswith("Must not appear: aurora, a photograph, photorealistic rendering.")
