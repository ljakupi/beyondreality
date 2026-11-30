import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.alignment import Alignment, Word
from brstudio.contracts.base import schema_version_of
from tests.contracts.paths import with_value

VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "duration_s": 3.0,
    "words": [
        {"text": "Look", "start_s": 0.1, "end_s": 0.4, "line_id": "h1"},
        {"text": "up.", "start_s": 0.4, "end_s": 0.7, "line_id": "h1"},
        {"text": "Saturn's", "start_s": 1.2, "end_s": 1.6, "line_id": "ch1-l1"},
        {"text": "rings", "start_s": 1.6, "end_s": 1.6, "line_id": "ch1-l1"},
        {"text": "shine.", "start_s": 1.7, "end_s": 2.9, "line_id": "ch1-l1"},
    ],
}


def _validate(data: dict[str, Any]) -> Alignment:
    return Alignment.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    return with_value(VALID, path, value)


def test_alignment_accepts_ordered_words() -> None:
    assert [w.text for w in _validate(VALID).words][:2] == ["Look", "up."]


def test_alignment_spans_each_line_from_its_first_to_its_last_word() -> None:
    assert _validate(VALID).line_spans == {"h1": (0.1, 0.7), "ch1-l1": (1.2, 2.9)}


def test_alignment_needs_at_least_one_word() -> None:
    with pytest.raises(ValidationError, match="words"):
        _validate(_with("words", []))


def test_alignment_rejects_a_word_that_ends_before_it_starts() -> None:
    with pytest.raises(ValidationError, match=r"word 3 \('rings'\) ends before it starts"):
        _validate(_with("words.3.end_s", 1.5))


def test_alignment_rejects_a_word_that_overlaps_the_one_before() -> None:
    overlap = r"word 2 \(.Saturn's.\) starts at 0\.6 s, before word 1 ends at 0\.7 s"
    with pytest.raises(ValidationError, match=overlap):
        _validate(_with("words.2.start_s", 0.6))


def test_alignment_rejects_a_word_past_the_end_of_the_audio() -> None:
    with pytest.raises(ValidationError, match=r"word 4 \('shine\.'\) ends after the audio"):
        _validate(_with("duration_s", 2.5))


def test_alignment_allows_the_last_word_to_end_a_rounding_error_past_the_audio() -> None:
    data = _with("words.4.end_s", 3.0000005)

    assert _validate(data).words[-1].end_s == 3.0000005


def test_alignment_rejects_a_line_that_comes_back_after_other_lines() -> None:
    with pytest.raises(
        ValidationError, match=r"word 4 \('shine\.'\) returns to line 'h1' after it ended"
    ):
        _validate(_with("words.4.line_id", "h1"))


@pytest.mark.parametrize(("path", "value"), [("words.0.start_s", -0.1), ("duration_s", 0)])
def test_alignment_rejects_times_out_of_range(path: str, value: float) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", maxsplit=1)[-1]):
        _validate(_with(path, value))


def test_alignment_rejects_a_blank_word() -> None:
    with pytest.raises(ValidationError, match="text"):
        _validate(_with("words.0.text", " "))


def test_alignment_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="start_s"):
        _validate(_with("words.0.start_s", "0.1"))


def test_alignment_round_trips_through_json() -> None:
    alignment = _validate(VALID)

    assert Alignment.model_validate_json(alignment.model_dump_json()) == alignment


def test_alignment_schema_leaves_out_the_derived_values() -> None:
    assert set(Alignment.model_json_schema()["properties"]) == {
        "schema_version",
        "duration_s",
        "words",
    }


def test_alignment_reports_its_kind_and_version() -> None:
    assert (Alignment.kind, schema_version_of(Alignment)) == ("alignment", "1.0")


@pytest.mark.parametrize("model", [Alignment, Word])
def test_alignment_documents_every_field(model: type[Alignment | Word]) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
