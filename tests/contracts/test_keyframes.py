import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.samples import sample_path
from tests.contracts.paths import with_value

VALID: dict[str, Any] = json.loads(sample_path("keyframes").read_text())


def _validate(data: dict[str, Any]) -> Keyframes:
    return Keyframes.model_validate_json(json.dumps(data))


def test_keyframes_schema_version_is_1_1() -> None:
    assert schema_version_of(Keyframes) == "1.1"


def test_keyframes_keeps_its_look_and_shots_in_order() -> None:
    keyframes = _validate(VALID)

    assert (keyframes.look, [shot.id for shot in keyframes.shots]) == (
        "painterly-matte",
        ["sh1", "sh2"],
    )


def test_keyframes_rejects_a_repeated_shot_id() -> None:
    with pytest.raises(ValidationError, match="duplicate shot id 'sh1'"):
        _validate(with_value(VALID, "shots.1.id", "sh1"))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("shots", []),
        ("look", "Cinematic Realism"),
        ("shots.0.seed", -1),
        ("shots.0.keyframe.path", "../outside.png"),
        ("references.0.subject", "  "),
        ("references.0.seed", -1),
        ("references.0.still.path", "../outside.png"),
    ],
)
def test_keyframes_rejects_an_invalid_value(path: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        _validate(with_value(VALID, path, value))


def test_keyframes_keeps_its_subject_references() -> None:
    keyframes = _validate(VALID)

    assert [(ref.subject, ref.still.path) for ref in keyframes.references] == [
        ("The ring", "images/ref-the-ring-b1b1b1b1.png")
    ]


def test_keyframes_accepts_no_subject_references() -> None:
    # A look whose image model takes no reference images makes none.
    assert _validate(with_value(VALID, "references", [])).references == ()


def test_keyframes_needs_its_references_stated() -> None:
    data = with_value(VALID, "references", [])
    del data["references"]

    with pytest.raises(ValidationError, match="references"):
        _validate(data)


def test_keyframes_rejects_a_subject_with_two_references() -> None:
    twice = [VALID["references"][0], VALID["references"][0]]

    with pytest.raises(ValidationError, match="duplicate reference subject 'The ring'"):
        _validate(with_value(VALID, "references", twice))


def test_keyframes_refuses_version_1_0() -> None:
    with pytest.raises(ValidationError, match="schema_version"):
        _validate(with_value(VALID, "schema_version", "1.0"))
