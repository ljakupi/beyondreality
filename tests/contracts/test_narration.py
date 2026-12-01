import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.narration import Narration
from brstudio.contracts.samples import sample_path
from tests.contracts.paths import with_value

VALID: dict[str, Any] = json.loads(sample_path("narration").read_text())


def _validate(data: dict[str, Any]) -> Narration:
    return Narration.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    return with_value(VALID, path, value)


def test_narration_schema_version_is_1_0() -> None:
    assert schema_version_of(Narration) == "1.0"


def test_narration_lasts_until_its_last_track_ends() -> None:
    assert _validate(VALID).duration_s == pytest.approx(3.0)


def test_narration_combined_alignment_puts_every_word_on_one_timeline() -> None:
    combined = _validate(VALID).combined_alignment()

    assert combined.duration_s == pytest.approx(3.0)
    assert [(w.text, w.start_s, w.line_id) for w in combined.words] == [
        ("Look", 0.1, "h1"),
        ("up.", 0.4, "h1"),
        ("Saturn's", 1.1, "ch1-l1"),
        ("rings", 1.5, "ch1-l1"),
        ("shine.", 2.0, "ch1-l1"),
    ]


def test_narration_rejects_a_gap_between_tracks() -> None:
    with pytest.raises(ValidationError, match=r"a gap of 0\.5 s between track 'hook'"):
        _validate(_with("tracks.1.at_s", 1.5))


def test_narration_rejects_a_first_track_that_starts_late() -> None:
    with pytest.raises(ValidationError, match=r"the first track 'hook' starts at 0\.2 s"):
        _validate(_with("tracks.0.at_s", 0.2))


def test_narration_rejects_overlapping_shots() -> None:
    with pytest.raises(ValidationError, match=r"an overlap of 0\.1 s between shot 'sh1'"):
        _validate(_with("shots.1.at_s", 1.0))


def test_narration_rejects_shots_that_stop_before_the_narration_ends() -> None:
    with pytest.raises(ValidationError, match=r"the last shot 'sh3' ends at 2\.8 s"):
        _validate(_with("shots.2.duration_s", 0.5))


def test_narration_rejects_a_repeated_shot_id() -> None:
    with pytest.raises(ValidationError, match="duplicate shot id 'sh1'"):
        _validate(_with("shots.1.id", "sh1"))


def test_narration_rejects_a_line_spoken_in_two_tracks() -> None:
    with pytest.raises(ValidationError, match="line 'h1' is spoken in tracks 'hook' and 'ch1'"):
        _validate(_with("tracks.1.alignment.words.0.line_id", "h1"))


def test_narration_rejects_a_peak_above_full_scale() -> None:
    with pytest.raises(ValidationError, match="peak_dbfs"):
        _validate(_with("tracks.0.peak_dbfs", 0.5))


def test_narration_rejects_a_speed_the_voice_cant_take() -> None:
    with pytest.raises(ValidationError, match="speed"):
        _validate(_with("tracks.0.speed", 1.5))
