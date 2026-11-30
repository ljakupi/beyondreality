import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.fact_check import ClaimCheck, FactCheckReport, Verdict

VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "checks": [
        {
            "claim_id": "c1",
            "verdict": "supported",
            "rationale": "Both excerpts say the rings are mostly water ice.",
            "confidence": 0.95,
        },
        {
            "claim_id": "c2",
            "verdict": "contested",
            "rationale": "The excerpt mentions rock but not how much.",
            "confidence": 0.6,
        },
        {
            "claim_id": "c3",
            "verdict": "removed",
            "rationale": "No excerpt supports it, so the line was cut.",
            "confidence": 1,
        },
    ],
}


def _validate(data: dict[str, Any]) -> FactCheckReport:
    return FactCheckReport.model_validate_json(json.dumps(data))


def _with_check(index: int, field: str, value: Any) -> dict[str, Any]:
    data = copy.deepcopy(VALID)
    data["checks"][index][field] = value
    return data


def test_fact_check_report_accepts_a_verdict_per_claim() -> None:
    report = _validate(VALID)

    assert [c.verdict for c in report.checks] == [
        Verdict.SUPPORTED,
        Verdict.CONTESTED,
        Verdict.REMOVED,
    ]


def test_fact_check_report_names_the_contested_claims() -> None:
    assert _validate(VALID).contested == ("c2",)


def test_fact_check_report_needs_at_least_one_check() -> None:
    with pytest.raises(ValidationError, match="checks"):
        _validate(VALID | {"checks": []})


def test_fact_check_report_rejects_a_claim_checked_twice() -> None:
    with pytest.raises(ValidationError, match="claim 'c1' is checked more than once"):
        _validate(_with_check(1, "claim_id", "c1"))


def test_fact_check_report_rejects_an_unknown_verdict() -> None:
    with pytest.raises(ValidationError, match="verdict"):
        _validate(_with_check(0, "verdict", "true"))


@pytest.mark.parametrize("value", [-0.1, 1.1])
def test_fact_check_report_rejects_a_confidence_outside_zero_to_one(value: float) -> None:
    with pytest.raises(ValidationError, match="confidence"):
        _validate(_with_check(0, "confidence", value))


def test_fact_check_report_rejects_a_blank_rationale() -> None:
    with pytest.raises(ValidationError, match="rationale"):
        _validate(_with_check(0, "rationale", " "))


def test_fact_check_report_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="confidence"):
        _validate(_with_check(0, "confidence", "0.9"))


def test_fact_check_report_round_trips_through_json() -> None:
    report = _validate(VALID)

    assert FactCheckReport.model_validate_json(report.model_dump_json()) == report


def test_fact_check_report_reports_its_kind_and_version() -> None:
    assert (FactCheckReport.kind, schema_version_of(FactCheckReport)) == (
        "fact_check_report",
        "1.0",
    )


@pytest.mark.parametrize("model", [FactCheckReport, ClaimCheck])
def test_fact_check_report_documents_every_field(
    model: type[FactCheckReport | ClaimCheck],
) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
