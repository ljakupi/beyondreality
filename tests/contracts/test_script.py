import copy
import json
import math
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.script import Chapter, Line, Script

VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "title": "What if Earth had rings",
    "hook": [
        {
            "id": "h1",
            "text": "Look up. Imagine a bright arc of ice.",
            "claim_ids": [],
            "estimated_s": 4.0,
        },
    ],
    "chapters": [
        {
            "id": "ch1",
            "title": "What rings are made of",
            "lines": [
                {
                    "id": "ch1-l1",
                    "text": "Saturn's rings are mostly water ice.",
                    "claim_ids": ["c1"],
                    "estimated_s": 3.5,
                },
                {
                    "id": "ch1-l2",
                    "text": "Some of it is rock, ground to dust.",
                    "claim_ids": ["c1", "c2"],
                    "estimated_s": 3.0,
                },
            ],
        },
        {
            "id": "ch2",
            "title": "Our sky, changed",
            "lines": [
                {
                    "id": "ch2-l1",
                    "text": "Nights would never be dark.",
                    "claim_ids": [],
                    "estimated_s": 2.5,
                }
            ],
        },
    ],
}


def _validate(data: dict[str, Any]) -> Script:
    return Script.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    """A deep copy of VALID with the dotted `path` (list indexes allowed) set to `value`."""
    data = copy.deepcopy(VALID)
    *parents, last = path.split(".")
    target: Any = data
    for part in parents:
        target = target[int(part)] if part.isdigit() else target[part]
    target[int(last) if last.isdigit() else last] = value
    return data


def test_script_accepts_a_hook_and_chapters() -> None:
    script = _validate(VALID)

    assert [c.id for c in script.chapters] == ["ch1", "ch2"]
    assert script.hook[0].claim_ids == ()


def test_script_lists_every_line_in_reading_order() -> None:
    assert [line.id for line in _validate(VALID).lines] == ["h1", "ch1-l1", "ch1-l2", "ch2-l1"]


def test_script_adds_up_the_estimated_duration() -> None:
    assert _validate(VALID).estimated_s == pytest.approx(13.0)


def test_script_collects_the_claims_it_cites_in_first_use_order() -> None:
    assert _validate(VALID).claim_ids == ("c1", "c2")


@pytest.mark.parametrize("path", ["hook", "chapters", "chapters.0.lines"])
def test_script_needs_at_least_one(path: str) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", maxsplit=1)[-1]):
        _validate(_with(path, []))


def test_script_rejects_a_line_id_used_twice() -> None:
    with pytest.raises(ValidationError, match="duplicate line id 'h1'"):
        _validate(_with("chapters.1.lines.0.id", "h1"))


def test_script_rejects_a_chapter_id_used_twice() -> None:
    with pytest.raises(ValidationError, match="duplicate chapter id 'ch1'"):
        _validate(_with("chapters.1.id", "ch1"))


def test_script_rejects_a_line_citing_a_claim_twice() -> None:
    with pytest.raises(ValidationError, match="line 'ch1-l1' cites claim 'c1' more than once"):
        _validate(_with("chapters.0.lines.0.claim_ids", ["c1", "c1"]))


@pytest.mark.parametrize("value", [0, -1.0])
def test_script_rejects_a_line_without_a_positive_duration(value: float) -> None:
    with pytest.raises(ValidationError, match="estimated_s"):
        _validate(_with("hook.0.estimated_s", value))


@pytest.mark.parametrize("value", [math.inf, math.nan])
def test_script_rejects_a_non_finite_duration(value: float) -> None:
    with pytest.raises(ValidationError, match="estimated_s"):
        Script.model_validate(_with("hook.0.estimated_s", value), strict=False)


@pytest.mark.parametrize("path", ["hook.0.text", "chapters.0.title", "title"])
def test_script_rejects_blank_text(path: str) -> None:
    with pytest.raises(ValidationError, match=path.rsplit(".", maxsplit=1)[-1]):
        _validate(_with(path, "  "))


def test_script_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="estimated_s"):
        _validate(_with("hook.0.estimated_s", "4.0"))


def test_script_round_trips_through_json() -> None:
    script = _validate(VALID)

    assert Script.model_validate_json(script.model_dump_json()) == script


def test_script_schema_leaves_out_the_derived_values() -> None:
    assert set(Script.model_json_schema()["properties"]) == {
        "schema_version",
        "title",
        "hook",
        "chapters",
    }


def test_script_reports_its_kind_and_version() -> None:
    assert (Script.kind, schema_version_of(Script)) == ("script", "1.0")


@pytest.mark.parametrize("model", [Script, Chapter, Line])
def test_script_documents_every_field(model: type[Script | Chapter | Line]) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
