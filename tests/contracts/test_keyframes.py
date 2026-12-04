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


def test_keyframes_schema_version_is_1_0() -> None:
    assert schema_version_of(Keyframes) == "1.0"


def test_keyframes_keeps_its_look_and_shots_in_order() -> None:
    keyframes = _validate(VALID)

    assert (keyframes.look, [shot.id for shot in keyframes.shots]) == (
        "cinematic-realism",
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
    ],
)
def test_keyframes_rejects_an_invalid_value(path: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        _validate(with_value(VALID, path, value))
