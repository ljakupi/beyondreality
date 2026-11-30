import math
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
        "feedback": ["The hook arrives at 22 s; move it into the first 15 s."],
        "escalate": False,
    }
    return fields | overrides


def test_gate_result_accepts_a_failed_gate_with_feedback() -> None:
    result = GateResult.model_validate(_fields())

    assert result.passed is False
    assert result.scores == {"hook_strength": 0.62, "pacing": 0.8}
    assert result.feedback == ("The hook arrives at 22 s; move it into the first 15 s.",)


def test_gate_result_accepts_a_passed_gate_without_feedback() -> None:
    result = GateResult.model_validate(_fields(passed=True, feedback=[]))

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
        GateResult.model_validate(_fields(feedback=[]))


def test_gate_result_rejects_blank_feedback_items() -> None:
    with pytest.raises(ValidationError, match="feedback"):
        GateResult.model_validate(_fields(feedback=["  "]))


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_gate_result_rejects_non_finite_scores(value: float) -> None:
    with pytest.raises(ValidationError, match="scores"):
        GateResult.model_validate(_fields(scores={"pacing": value}))


@pytest.mark.parametrize("name", ["", "Pacing", "hook strength", "1st_pass"])
def test_gate_result_rejects_score_names_that_are_not_snake_case(name: str) -> None:
    with pytest.raises(ValidationError, match="scores"):
        GateResult.model_validate(_fields(scores={name: 0.5}))


def test_gate_result_reports_its_kind_and_version() -> None:
    assert (GateResult.kind, schema_version_of(GateResult)) == ("gate_result", "1.0")


def test_gate_result_schema_is_as_strict_as_the_model() -> None:
    properties = GateResult.model_json_schema()["properties"]

    assert properties["scores"]["additionalProperties"] is False
    assert properties["feedback"]["items"]["pattern"] == r"\S"


def test_gate_result_documents_every_field() -> None:
    undocumented = [
        name for name, field in GateResult.model_fields.items() if not field.description
    ]

    assert undocumented == []
