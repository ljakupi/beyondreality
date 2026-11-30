import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.qc import QCCheck, QCReport
from tests.contracts.paths import with_value

VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "master_sha256": "9c" * 32,
    "checks": [
        {"name": "transcript_diff", "passed": True, "details": "Word error rate 1.2%."},
        {
            "name": "frame_review",
            "passed": False,
            "details": "sh4 shows a watermark in the lower right corner.",
        },
    ],
    "flagged_shot_ids": ["sh4"],
    "ai_disclosure": True,
}


def _validate(data: dict[str, Any]) -> QCReport:
    return QCReport.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    return with_value(VALID, path, value)


def _all_passed(**overrides: Any) -> dict[str, Any]:
    data = _with("checks.1.passed", True)
    data["flagged_shot_ids"] = []
    return data | overrides


def test_qc_report_accepts_checks_and_flagged_shots() -> None:
    report = _validate(VALID)

    assert report.flagged_shot_ids == ("sh4",)
    assert report.failed == ("frame_review",)


def test_qc_report_fails_while_any_check_fails() -> None:
    assert _validate(VALID).passed is False


def test_qc_report_passes_when_every_check_passes_and_disclosure_is_set() -> None:
    assert _validate(_all_passed()).passed is True


def test_qc_report_fails_without_the_ai_disclosure() -> None:
    assert _validate(_all_passed(ai_disclosure=False)).passed is False


def test_qc_report_needs_at_least_one_check() -> None:
    with pytest.raises(ValidationError, match="checks"):
        _validate(_with("checks", []))


def test_qc_report_rejects_a_check_name_used_twice() -> None:
    with pytest.raises(ValidationError, match="duplicate check 'transcript_diff'"):
        _validate(_with("checks.1.name", "transcript_diff"))


def test_qc_report_rejects_a_shot_flagged_twice() -> None:
    with pytest.raises(ValidationError, match="shot 'sh4' is flagged more than once"):
        _validate(_with("flagged_shot_ids", ["sh4", "sh4"]))


def test_qc_report_rejects_flagged_shots_when_every_check_passed() -> None:
    with pytest.raises(ValidationError, match="shots are flagged but every check passed"):
        _validate(_all_passed(flagged_shot_ids=["sh4"]))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("checks.0.name", "Transcript Diff"),
        ("checks.0.details", ""),
        ("master_sha256", "not-a-hash"),
        ("flagged_shot_ids", ["Shot 4"]),
    ],
)
def test_qc_report_rejects_bad_values(path: str, value: Any) -> None:
    field = next(part for part in reversed(path.split(".")) if not part.isdigit())
    with pytest.raises(ValidationError, match=field):
        _validate(_with(path, value))


def test_qc_report_json_does_not_coerce_types() -> None:
    with pytest.raises(ValidationError, match="ai_disclosure"):
        _validate(_with("ai_disclosure", "true"))


def test_qc_report_round_trips_through_json() -> None:
    report = _validate(VALID)

    assert QCReport.model_validate_json(report.model_dump_json()) == report


def test_qc_report_schema_leaves_out_the_derived_values() -> None:
    assert set(QCReport.model_json_schema()["properties"]) == {
        "schema_version",
        "master_sha256",
        "checks",
        "flagged_shot_ids",
        "ai_disclosure",
    }


def test_qc_report_reports_its_kind_and_version() -> None:
    assert (QCReport.kind, schema_version_of(QCReport)) == ("qc_report", "1.0")


@pytest.mark.parametrize("model", [QCReport, QCCheck])
def test_qc_report_documents_every_field(model: type[QCReport | QCCheck]) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
