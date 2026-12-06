"""Which subjects get a reference still, and what their files are called (#158)."""

from pathlib import Path

import pytest

from brstudio.contracts.storyboard import (
    CameraMove,
    Scene,
    Shot,
    ShotTier,
    Storyboard,
    VisualNote,
)
from brstudio.stages.stills import StillSpec, recurring_subjects, shots_sent, subject_slug
from tests.stages.conftest import FLAT_LOOK


def _note(subject: str, *, reference: bool = True) -> VisualNote:
    return VisualNote(
        subject=subject,
        appearance="Its look.",
        motion="Still.",
        pitfalls="none",
        reference=reference,
    )


def _shot(shot_id: str, *subjects: str) -> Shot:
    return Shot(
        id=shot_id,
        line_ids=("h1",),
        duration_s=4.0,
        prompt="A shore.",
        negative_prompt=None,
        camera_move=CameraMove.STATIC,
        atmosphere="dusk",
        motion="Nothing moves.",
        tier=ShotTier.MOTION,
        subjects=subjects,
    )


def _board(notes: tuple[VisualNote, ...], *shots: Shot) -> Storyboard:
    return Storyboard(
        schema_version="2.3",
        style="Fine grain",
        visual_notes=notes,
        scenes=(Scene(id="sc1", description="The shore.", shots=shots),),
    )


WOMAN, DOG, BOAT = _note("The woman"), _note("The dog"), _note("The boat")


def test_recurring_subjects_lists_the_notes_two_or_more_shots_show_in_notes_order() -> None:
    board = _board(
        (WOMAN, DOG, BOAT),
        _shot("sh1", "The dog", "The woman"),
        _shot("sh2", "The woman", "The boat"),
        _shot("sh3", "The dog"),
    )

    assert recurring_subjects(board) == (WOMAN, DOG)


def test_recurring_subjects_counts_a_shot_listing_a_subject_twice_once() -> None:
    board = _board((WOMAN,), _shot("sh1", "The woman", "The woman"), _shot("sh2"))

    assert recurring_subjects(board) == ()


def test_recurring_subjects_leaves_out_a_note_that_needs_no_reference() -> None:
    leaf = _note("The leaf", reference=False)
    board = _board(
        (WOMAN, leaf),
        _shot("sh1", "The woman", "The leaf"),
        _shot("sh2", "The woman", "The leaf"),
    )

    assert recurring_subjects(board) == (WOMAN,)


def test_recurring_subjects_is_empty_without_visual_notes() -> None:
    board = _board((), _shot("sh1", "The woman"), _shot("sh2", "The woman"))

    assert recurring_subjects(board) == ()


def _spec(max_images: int) -> StillSpec:
    """A spec with one look reference and saved references for the woman, then the dog."""
    subjects = (("The woman", Path("ref-woman.png")), ("The dog", Path("ref-dog.png")))
    return StillSpec("flat", FLAT_LOOK, "Fine grain", (Path("style.png"),), max_images, subjects)


def test_shots_sent_lists_the_shots_that_carry_a_subjects_reference() -> None:
    board = _board((WOMAN, DOG), _shot("sh1", "The woman"), _shot("sh2"), _shot("sh3", "The woman"))

    assert shots_sent(board, _spec(max_images=3), "The woman") == ("sh1", "sh3")


def test_shots_sent_leaves_out_a_shot_with_no_room_for_the_subjects_reference() -> None:
    # Room for one subject beside the look's reference: sh1 carries the woman, not the dog.
    board = _board((WOMAN, DOG), _shot("sh1", "The woman", "The dog"), _shot("sh2", "The dog"))

    assert shots_sent(board, _spec(max_images=2), "The dog") == ("sh2",)


@pytest.mark.parametrize(
    ("subject", "slug"),
    [
        ("The woman", "the-woman"),
        ("Saturn's B ring", "saturn-s-b-ring"),
        ("Café owner", "cafe-owner"),
        ("雪", "subject"),
        ("A" * 60, "a" * 40),
    ],
)
def test_subject_slug_keeps_letters_and_digits_for_a_file_name(subject: str, slug: str) -> None:
    assert subject_slug(subject) == slug
