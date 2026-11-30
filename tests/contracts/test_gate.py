import copy
import json
import math
import pickle
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.gate import GateResult


def _fields(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "schema_version": "1.0",
        "passed": False,
        "scores": {"hook_strength": 0.62, "pacing": 0.8},
        "feedback": ("The hook arrives at 22 s; move it into the first 15 s.",),
        "escalate": False,
    }
    return fields | overrides


def test_gate_result_accepts_a_failed_gate_with_feedback() -> None:
    result = GateResult.model_validate(_fields())

    assert result.passed is False
    assert result.scores == {"hook_strength": 0.62, "pacing": 0.8}
    assert result.feedback == ("The hook arrives at 22 s; move it into the first 15 s.",)


def test_gate_result_accepts_a_passed_gate_without_feedback() -> None:
    result = GateResult.model_validate(_fields(passed=True, feedback=()))

    assert result.passed is True


def test_gate_result_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        GateResult.model_validate(_fields(verdict="ok"))


def test_gate_result_is_frozen() -> None:
    result = GateResult.model_validate(_fields())

    with pytest.raises(ValidationError, match="frozen"):
        result.passed = True  # type: ignore[misc]


def test_gate_result_requires_a_schema_version() -> None:
    fields = _fields()
    del fields["schema_version"]

    with pytest.raises(ValidationError, match="schema_version"):
        GateResult.model_validate(fields)


def test_gate_result_rejects_another_schema_version() -> None:
    with pytest.raises(ValidationError, match="schema_version"):
        GateResult.model_validate(_fields(schema_version="2.0"))


def test_gate_result_rejects_a_passed_gate_that_escalates() -> None:
    with pytest.raises(ValidationError, match="a passed gate can't escalate"):
        GateResult.model_validate(_fields(passed=True, escalate=True))


def test_gate_result_rejects_a_failed_gate_without_feedback() -> None:
    with pytest.raises(ValidationError, match="a failed gate needs at least one feedback item"):
        GateResult.model_validate(_fields(feedback=()))


def test_gate_result_rejects_blank_feedback_items() -> None:
    with pytest.raises(ValidationError, match="feedback"):
        GateResult.model_validate(_fields(feedback=("  ",)))


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_gate_result_rejects_non_finite_scores(value: float) -> None:
    with pytest.raises(ValidationError, match="scores"):
        GateResult.model_validate(_fields(scores={"pacing": value}))


@pytest.mark.parametrize("name", ["", "Pacing", "hook strength", "1st_pass"])
def test_gate_result_rejects_score_names_that_are_not_snake_case(name: str) -> None:
    with pytest.raises(ValidationError, match="scores"):
        GateResult.model_validate(_fields(scores={name: 0.5}))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("passed", '"true"'),
        ("escalate", "0"),
        ("scores", '{"pacing": "0.5"}'),
        ("scores", '{"pacing": true}'),
        ("feedback", '"one string"'),
    ],
)
def test_gate_result_json_does_not_coerce_types(field: str, value: str) -> None:
    raw = json.dumps(_fields(**{field: None})).replace("null", value)

    with pytest.raises(ValidationError, match=field):
        GateResult.model_validate_json(raw)


def test_gate_result_json_accepts_whole_numbers_as_scores() -> None:
    raw = json.dumps(_fields(scores={"pacing": 1}, feedback=["Tighten chapter 2."]))

    assert GateResult.model_validate_json(raw).scores == {"pacing": 1.0}


def test_gate_result_scores_are_read_only() -> None:
    result = GateResult.model_validate(_fields())

    with pytest.raises(TypeError):
        result.scores["pacing"] = 1.0  # type: ignore[index]


@pytest.mark.parametrize(
    "clone",
    [
        copy.deepcopy,
        lambda r: pickle.loads(pickle.dumps(r)),
        lambda r: r.model_copy(deep=True),
        lambda r: GateResult.model_validate(r.model_dump()),
    ],
)
def test_gate_result_survives_copy_and_pickle(clone: Callable[[GateResult], GateResult]) -> None:
    result = GateResult.model_validate(_fields())

    assert clone(result) == result


def test_gate_result_is_hashable() -> None:
    first = GateResult.model_validate(_fields())
    second = GateResult.model_validate(_fields())

    assert hash(first) == hash(second)


def test_gate_result_round_trips_through_json() -> None:
    result = GateResult.model_validate(_fields())

    assert GateResult.model_validate_json(result.model_dump_json()) == result


def test_gate_result_reports_its_kind_and_version() -> None:
    assert (GateResult.kind, schema_version_of(GateResult)) == ("gate_result", "1.0")


def test_gate_result_schema_is_as_strict_as_the_model() -> None:
    properties = GateResult.model_json_schema()["properties"]

    assert properties["scores"]["additionalProperties"] is False
    assert properties["feedback"]["items"]["pattern"] == r"\S"


def test_gate_result_serialization_schema_keeps_the_score_names() -> None:
    scores = GateResult.model_json_schema(mode="serialization")["properties"]["scores"]

    assert scores["patternProperties"] == {"^[a-z][a-z0-9_]*$": {"type": "number"}}


def test_gate_result_documents_every_field() -> None:
    undocumented = [
        name for name, field in GateResult.model_fields.items() if not field.description
    ]

    assert undocumented == []
