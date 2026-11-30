import json
from pathlib import Path
from typing import ClassVar, Literal

import pytest
from pydantic import Field

from brstudio.contracts.base import Artifact
from brstudio.contracts.gate import GateResult
from brstudio.contracts.registry import ARTIFACTS
from brstudio.contracts.schemas import (
    Drift,
    find_drift,
    render_schemas,
    schema_filename,
    write_schemas,
)

REPO_SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"


class _GateResultWithReviewer(GateResult):
    """GateResult as it would be after someone adds a field and forgets `make schemas`."""

    reviewer: str = Field(description="Who graded the output.")


class _Report(Artifact):
    kind: ClassVar[str] = "report"
    schema_version: Literal["2.3"] = Field(description="Version of this contract.")


def test_schema_filename_uses_kind_and_major_version() -> None:
    assert schema_filename(_Report) == "report.v2.json"


def test_render_schemas_writes_one_file_per_registered_kind() -> None:
    assert sorted(render_schemas()) == sorted(schema_filename(m) for m in ARTIFACTS.values())


def test_render_schemas_produces_a_draft_2020_12_json_schema() -> None:
    schema = json.loads(render_schemas([GateResult])["gate_result.v1.json"])

    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["additionalProperties"] is False
    assert schema["properties"]["schema_version"]["const"] == "1.0"
    assert "schema_version" in schema["required"]


def test_render_schemas_is_stable() -> None:
    assert render_schemas() == render_schemas()


def test_committed_schemas_match_the_models() -> None:
    drift = find_drift(render_schemas(), REPO_SCHEMAS)

    assert not drift, drift.describe()


def test_find_drift_reports_a_model_changed_without_re_export(tmp_path: Path) -> None:
    write_schemas(render_schemas([GateResult]), tmp_path)

    drift = find_drift(render_schemas([_GateResultWithReviewer]), tmp_path)

    assert drift == Drift(missing=(), changed=("gate_result.v1.json",), stale=())


def test_find_drift_reports_a_missing_schema(tmp_path: Path) -> None:
    drift = find_drift(render_schemas([GateResult]), tmp_path)

    assert drift == Drift(missing=("gate_result.v1.json",), changed=(), stale=())


def test_find_drift_reports_a_stale_schema(tmp_path: Path) -> None:
    (tmp_path / "old_kind.v1.json").write_text("{}\n")

    drift = find_drift({}, tmp_path)

    assert drift == Drift(missing=(), changed=(), stale=("old_kind.v1.json",))


@pytest.mark.parametrize("name", ["README.md", "notes.json", "gate_result.valid.json"])
def test_find_drift_ignores_files_not_named_like_a_schema(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_text("{}\n")

    assert not find_drift({}, tmp_path)


def test_write_schemas_never_removes_other_json_files(tmp_path: Path) -> None:
    (tmp_path / "gate_result.valid.json").write_text("{}\n")

    write_schemas(render_schemas([GateResult]), tmp_path)

    assert (tmp_path / "gate_result.valid.json").read_text() == "{}\n"


def test_drift_describe_names_each_file_and_the_fix() -> None:
    drift = Drift(missing=("a.v1.json",), changed=("b.v1.json",), stale=("c.v1.json",))

    assert drift.describe() == (
        "schemas/ doesn't match the models. Run: make schemas\n"
        "  missing: a.v1.json\n"
        "  changed: b.v1.json\n"
        "  stale: c.v1.json"
    )


def test_write_schemas_makes_the_directory_match(tmp_path: Path) -> None:
    (tmp_path / "old_kind.v1.json").write_text("{}\n")
    (tmp_path / "README.md").write_text("notes\n")
    rendered = render_schemas([GateResult, _Report])

    changes = write_schemas(rendered, tmp_path)

    assert changes == Drift(
        missing=("gate_result.v1.json", "report.v2.json"), changed=(), stale=("old_kind.v1.json",)
    )
    assert not find_drift(rendered, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "README.md",
        "gate_result.v1.json",
        "report.v2.json",
    ]


def test_write_schemas_creates_a_missing_directory(tmp_path: Path) -> None:
    target = tmp_path / "schemas"

    write_schemas(render_schemas([GateResult]), target)

    assert (target / "gate_result.v1.json").is_file()
