import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.samples import sample_path
from brstudio.contracts.visuals import Visuals
from tests.contracts.paths import with_value

VALID: dict[str, Any] = json.loads(sample_path("visuals").read_text())


def _validate(data: dict[str, Any]) -> Visuals:
    return Visuals.model_validate_json(json.dumps(data))


def test_visuals_schema_version_is_1_0() -> None:
    assert schema_version_of(Visuals) == "1.0"


def test_visuals_keeps_its_shots_in_order() -> None:
    assert [shot.id for shot in _validate(VALID).shots] == ["sh1", "sh2"]


def test_visuals_rejects_a_repeated_shot_id() -> None:
    with pytest.raises(ValidationError, match="duplicate shot id 'sh1'"):
        _validate(with_value(VALID, "shots.1.id", "sh1"))


def test_visuals_needs_at_least_one_shot() -> None:
    with pytest.raises(ValidationError, match="shots"):
        _validate(with_value(VALID, "shots", []))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("shots.0.spec.fps", 0),
        ("shots.0.spec.duration_s", 0),
        ("shots.0.spec.resolution.width", 0),
        ("shots.0.keyframe_seed", -1),
        ("shots.0.requested_s", 0),
    ],
)
def test_visuals_rejects_an_impossible_value(path: str, value: object) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", 1)[-1]):
        _validate(with_value(VALID, path, value))
