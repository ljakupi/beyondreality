"""The gate config (`gates.yaml`): strict, with an entry per stage."""

from pathlib import Path

import pytest

from brstudio.config.gates import DEFAULT_GATES_PATH, Autonomy, load_gates
from brstudio.errors import GatesConfigError

GATES = """\
stages:
  script:
    autonomy: L2
    max_attempts: 3
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "gates.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_gates_reads_a_stage_entry(tmp_path: Path) -> None:
    gates = load_gates(_write(tmp_path, GATES))

    stage = gates.stage("script")

    assert (stage.autonomy, stage.max_attempts) == (Autonomy.L2, 3)


def test_load_gates_reads_the_shipped_file_with_the_script_stage() -> None:
    gates = load_gates(DEFAULT_GATES_PATH)

    assert gates.stage("script").autonomy is Autonomy.L2


def test_gates_stage_names_the_known_stages_when_one_is_missing(tmp_path: Path) -> None:
    gates = load_gates(_write(tmp_path, GATES))

    with pytest.raises(GatesConfigError, match=r"no entry for stage 'storyboard'.*script"):
        gates.stage("storyboard")


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        pytest.param(GATES + "    colour: red\n", "stages.script.colour", id="unknown-field"),
        pytest.param(GATES.replace("L2", "L5"), "stages.script.autonomy", id="bad-autonomy"),
        pytest.param(GATES.replace("3", "0"), "stages.script.max_attempts", id="no-attempts"),
        pytest.param(GATES.replace("3", '"3"'), "stages.script.max_attempts", id="string-number"),
        pytest.param(GATES.replace("script", "Script"), "stages.Script", id="bad-stage-name"),
        pytest.param("stages: {}\n", "stages", id="no-stages"),
        pytest.param(GATES + "  script:\n    autonomy: L3\n", "duplicate key", id="repeated"),
    ],
)
def test_load_gates_refuses_a_bad_file_naming_where(
    tmp_path: Path, text: str, problem: str
) -> None:
    with pytest.raises(GatesConfigError) as caught:
        load_gates(_write(tmp_path, text))

    assert problem in str(caught.value)


def test_autonomy_l0_needs_a_human() -> None:
    assert [level.needs_human for level in Autonomy] == [True, False, False, False]
