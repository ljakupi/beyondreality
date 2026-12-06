import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.storyboard import (
    CameraMove,
    Scene,
    Shot,
    ShotTier,
    Storyboard,
    VisualNote,
)
from tests.contracts.paths import with_value


def _shot(shot_id: str, line_ids: list[str], **overrides: Any) -> dict[str, Any]:
    shot: dict[str, Any] = {
        "id": shot_id,
        "line_ids": line_ids,
        "duration_s": 4.0,
        "prompt": "Earth seen from orbit with a thin bright ring, golden hour",
        "negative_prompt": "text, watermark",
        "camera_move": "push_in",
        "atmosphere": "Calm, awe, warm rim light",
        "motion": "Clouds drift slowly below; the ring stays rigid and still.",
        "tier": "motion",
        "subjects": [],
    }
    return shot | overrides


NOTE: dict[str, Any] = {
    "subject": "The ring seen from orbit",
    "appearance": "A flat, thin disc of pale ice in the equatorial plane, lit by the Sun.",
    "motion": "Rigid: it never ripples or bends.",
    "pitfalls": "a rainbow, a halo, a tilted ellipse floating free of the globe",
    "reference": False,
}

VALID: dict[str, Any] = {
    "schema_version": "2.3",
    "style": "Kodak Portra 400 look, natural colour, fine grain",
    "visual_notes": [NOTE],
    "scenes": [
        {
            "id": "sc1",
            "description": "The hook: a ringed Earth from space.",
            "shots": [
                _shot("sh1", ["h1"], tier="hero", camera_move="orbit", subjects=[NOTE["subject"]]),
                _shot("sh2", ["h1", "ch1-l1"], negative_prompt=None),
            ],
        },
        {
            "id": "sc2",
            "description": "What the rings are made of.",
            "shots": [
                _shot("sh3", ["ch1-l1"], tier="still", camera_move="static"),
                _shot("sh4", ["ch1-l2"]),
            ],
        },
    ],
}


def _validate(data: dict[str, Any]) -> Storyboard:
    return Storyboard.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    return with_value(VALID, path, value)


def test_storyboard_accepts_scenes_of_shots() -> None:
    storyboard = _validate(VALID)

    first = storyboard.scenes[0].shots[0]
    assert (first.tier, first.camera_move) == (ShotTier.HERO, CameraMove.ORBIT)
    assert storyboard.scenes[0].shots[1].negative_prompt is None


def test_storyboard_lists_every_shot_in_order() -> None:
    assert [s.id for s in _validate(VALID).shots] == ["sh1", "sh2", "sh3", "sh4"]


def test_storyboard_adds_up_the_duration() -> None:
    assert _validate(VALID).duration_s == pytest.approx(16.0)


@pytest.mark.parametrize("path", ["scenes", "scenes.0.shots", "scenes.0.shots.0.line_ids"])
def test_storyboard_needs_at_least_one(path: str) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", maxsplit=1)[-1]):
        _validate(_with(path, []))


def test_storyboard_rejects_a_scene_id_used_twice() -> None:
    with pytest.raises(ValidationError, match="duplicate scene id 'sc1'"):
        _validate(_with("scenes.1.id", "sc1"))


def test_storyboard_rejects_a_shot_id_used_twice_across_scenes() -> None:
    with pytest.raises(ValidationError, match="duplicate shot id 'sh1'"):
        _validate(_with("scenes.1.shots.0.id", "sh1"))


def test_storyboard_rejects_a_shot_listing_a_line_twice() -> None:
    with pytest.raises(ValidationError, match="shot 'sh4' lists line 'ch1-l2' more than once"):
        _validate(_with("scenes.1.shots.1.line_ids", ["ch1-l2", "ch1-l2"]))


def test_storyboard_rejects_a_line_that_comes_back_after_other_lines() -> None:
    with pytest.raises(
        ValidationError, match="shot 'sh4' returns to line 'h1' after the narration moved on"
    ):
        _validate(_with("scenes.1.shots.1.line_ids", ["h1"]))


@pytest.mark.parametrize(
    ("first", "second"),
    [(["h1", "ch1-l1"], ["h1"]), (["h1"], ["ch1-l1", "h1"])],
    ids=["back-in-the-next-shot", "back-within-the-next-shot"],
)
def test_storyboard_rejects_a_line_heard_again_after_another(
    first: list[str], second: list[str]
) -> None:
    data = _with("scenes.0.shots.0.line_ids", first)
    data["scenes"][0]["shots"][1]["line_ids"] = second
    data["scenes"][1]["shots"][0]["line_ids"] = ["ch1-l2"]
    data["scenes"][1]["shots"][1]["line_ids"] = ["ch1-l3"]

    with pytest.raises(ValidationError, match="returns to line 'h1' after the narration moved on"):
        _validate(data)


def test_storyboard_accepts_a_line_spread_over_consecutive_shots_in_two_scenes() -> None:
    # ch1-l1 runs from sh2 (scene 1) into sh3 (scene 2).
    assert _validate(VALID).scenes[1].shots[0].line_ids == ("ch1-l1",)


@pytest.mark.parametrize("value", [0, -2.0])
def test_storyboard_rejects_a_shot_without_a_positive_duration(value: float) -> None:
    with pytest.raises(ValidationError, match="duration_s"):
        _validate(_with("scenes.0.shots.0.duration_s", value))


@pytest.mark.parametrize(("field", "value"), [("tier", "premium"), ("camera_move", "zoom")])
def test_storyboard_rejects_an_unknown_choice(field: str, value: str) -> None:
    with pytest.raises(ValidationError, match=field):
        _validate(_with(f"scenes.0.shots.0.{field}", value))


@pytest.mark.parametrize("field", ["prompt", "atmosphere", "negative_prompt", "motion"])
def test_storyboard_rejects_blank_text(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        _validate(_with(f"scenes.0.shots.0.{field}", " "))


def test_storyboard_needs_negative_prompt_stated_even_when_null() -> None:
    data = _with("scenes.0.shots.1.negative_prompt", None)
    del data["scenes"][0]["shots"][1]["negative_prompt"]

    with pytest.raises(ValidationError, match="negative_prompt"):
        _validate(data)


def test_storyboard_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="duration_s"):
        _validate(_with("scenes.0.shots.0.duration_s", "4"))


def test_storyboard_round_trips_through_json() -> None:
    storyboard = _validate(VALID)

    assert Storyboard.model_validate_json(storyboard.model_dump_json()) == storyboard


def test_storyboard_schema_leaves_out_the_derived_values() -> None:
    assert set(Storyboard.model_json_schema()["properties"]) == {
        "schema_version",
        "style",
        "visual_notes",
        "scenes",
    }


def test_storyboard_reports_its_kind_and_version() -> None:
    assert (Storyboard.kind, schema_version_of(Storyboard)) == ("storyboard", "2.3")


@pytest.mark.parametrize("model", [Storyboard, VisualNote, Scene, Shot])
def test_storyboard_documents_every_field(
    model: type[Storyboard | VisualNote | Scene | Shot],
) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []


def test_storyboard_needs_each_shots_motion() -> None:
    data = _with("scenes.0.shots.0.motion", None)
    del data["scenes"][0]["shots"][0]["motion"]

    with pytest.raises(ValidationError, match="motion"):
        _validate(data)


@pytest.mark.parametrize("old", ["1.0", "1.1", "2.0", "2.1", "2.2"])
def test_storyboard_refuses_an_older_version(old: str) -> None:
    with pytest.raises(ValidationError, match="schema_version"):
        _validate(_with("schema_version", old))


def test_storyboard_needs_the_films_style() -> None:
    data = _with("style", None)
    del data["style"]

    with pytest.raises(ValidationError, match="style"):
        _validate(data)


def test_storyboard_keeps_its_visual_notes() -> None:
    assert _validate(VALID).visual_notes == (VisualNote(**NOTE),)


def test_storyboard_needs_each_visual_note_to_say_whether_it_needs_a_reference() -> None:
    data = _with("style", VALID["style"])
    del data["visual_notes"][0]["reference"]

    with pytest.raises(ValidationError, match="reference"):
        _validate(data)


def test_storyboard_accepts_an_empty_list_of_visual_notes() -> None:
    # An upgraded 2.0 file has none; the stage's gate asks a new storyboard for them.
    assert _validate(_with("visual_notes", [])).visual_notes == ()


def test_storyboard_needs_its_visual_notes_stated() -> None:
    data = _with("style", VALID["style"])
    del data["visual_notes"]

    with pytest.raises(ValidationError, match="visual_notes"):
        _validate(data)


@pytest.mark.parametrize("field", ["subject", "appearance", "motion", "pitfalls"])
def test_storyboard_rejects_a_blank_visual_note(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        _validate(_with(f"visual_notes.0.{field}", "   "))


def test_storyboard_schema_asks_for_the_visual_notes_before_the_scenes() -> None:
    # The model writes in schema order: its notes on the film's subjects first, then the shots.
    names = list(Storyboard.model_json_schema()["properties"])

    assert names.index("visual_notes") < names.index("scenes")


def test_storyboard_keeps_the_subjects_each_shot_shows() -> None:
    board = _validate(VALID)

    assert [shot.subjects for shot in board.shots] == [(NOTE["subject"],), (), (), ()]


def test_storyboard_needs_each_shots_subjects_stated() -> None:
    data = _with("scenes.0.shots.1.subjects", [])
    del data["scenes"][0]["shots"][1]["subjects"]

    with pytest.raises(ValidationError, match="subjects"):
        _validate(data)


def test_storyboard_rejects_a_blank_subject() -> None:
    with pytest.raises(ValidationError, match="subjects"):
        _validate(_with("scenes.0.shots.0.subjects", ["  "]))
