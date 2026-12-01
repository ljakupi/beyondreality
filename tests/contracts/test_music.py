import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.music import Music
from brstudio.contracts.samples import sample_path
from tests.contracts.paths import with_value

VALID: dict[str, Any] = json.loads(sample_path("music").read_text())


def _validate(data: dict[str, Any]) -> Music:
    return Music.model_validate_json(json.dumps(data))


def test_music_schema_version_is_1_0() -> None:
    assert schema_version_of(Music) == "1.0"


def test_music_keeps_its_beds_in_order() -> None:
    assert [bed.id for bed in _validate(VALID).beds] == ["bed", "outro"]


def test_music_bed_ends_after_its_length() -> None:
    assert _validate(VALID).beds[1].end_s == pytest.approx(102.0)


def test_music_holds_a_fake_bed_without_a_licence() -> None:
    assert _validate(VALID).beds[1].licence is None


def test_music_rejects_a_repeated_bed_id() -> None:
    with pytest.raises(ValidationError, match="duplicate bed id 'bed'"):
        _validate(with_value(VALID, "beds.1.id", "bed"))


def test_music_rejects_overlapping_beds() -> None:
    with pytest.raises(ValidationError, match="bed 'outro' starts at 80 s, before 'bed' ends"):
        _validate(with_value(VALID, "beds.1.at_s", 80.0))


def test_music_needs_at_least_one_bed() -> None:
    with pytest.raises(ValidationError, match="beds"):
        _validate(with_value(VALID, "beds", []))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("beds.0.duration_s", 0),
        ("beds.0.requested_s", -1),
        ("beds.0.at_s", -0.5),
        ("beds.0.loudness.integrated_lufs", -71),
        ("beds.0.loudness.true_peak_dbtp", 21),
        ("beds.0.licence.provider", "Eleven Labs"),
        ("beds.0.licence.terms_url", " "),
    ],
)
def test_music_rejects_an_impossible_value(path: str, value: object) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", 1)[-1]):
        _validate(with_value(VALID, path, value))
