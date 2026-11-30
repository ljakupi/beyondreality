"""Every contract has a valid and an invalid fixture, and each behaves as its name says."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import validation_problems
from brstudio.contracts.registry import ARTIFACTS

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contracts"


def _fixtures(suffix: str) -> list[Path]:
    return sorted(FIXTURES.glob(f"*.{suffix}*.json"))


@pytest.mark.parametrize("kind", ARTIFACTS)
def test_fixtures_exist_for_every_kind(kind: str) -> None:
    assert (FIXTURES / f"{kind}.valid.json").is_file()
    assert (FIXTURES / f"{kind}.invalid.json").is_file()


@pytest.mark.parametrize("path", _fixtures("valid"), ids=lambda p: p.name)
def test_valid_fixture_validates(path: Path) -> None:
    kind = path.name.split(".")[0]

    ARTIFACTS[kind].model_validate_json(path.read_bytes())


# Why each invalid fixture fails: one text per problem it must report, and no other problems,
# so a fixture can't pass for an unrelated reason after a contract changes.
INVALID_BECAUSE: dict[str, tuple[str, ...]] = {
    "alignment": ("starts at 0.6 s, before word 1 ends at 0.7 s",),
    "asset_ref": ("a video needs an fps",),
    "brand_bible": (
        "narrator: the backup voice must differ from the primary voice",
        "look.lut: String should match pattern",
        "look.palette.text: String should match pattern",
        "pillars: the pillar shares must add up to 1",
    ),
    "dossier": ("claim 'c2' cites unknown source 's9'",),
    "fact_check_report": ("claim 'c1' is checked more than once",),
    "gate_result": (
        "scores.Hook Strength.[key]: String should match pattern",
        "verdict: Extra inputs are not permitted",
    ),
    "packaging": ("chapter 'Our sky, changed' at 10.0 s must start after 15.0 s",),
    "qc_report": ("shots are flagged but every check passed",),
    "script": ("duplicate line id 'ch1-l1'",),
    "sound_plan": ("music cue 'm2' starts at 40.0 s, before 'm1' ends at 45.0 s",),
    "storyboard": ("shot 'sh4' returns to line 'h1' after the narration moved on",),
}


def test_every_kind_says_why_its_invalid_fixture_fails() -> None:
    assert set(INVALID_BECAUSE) == set(ARTIFACTS)


@pytest.mark.parametrize("path", _fixtures("invalid"), ids=lambda p: p.name)
def test_invalid_fixture_is_rejected_for_its_stated_reasons(path: Path) -> None:
    kind = path.name.split(".")[0]

    with pytest.raises(ValidationError) as caught:
        ARTIFACTS[kind].model_validate_json(path.read_bytes())

    problems = validation_problems(caught.value)
    expected = INVALID_BECAUSE[kind]
    assert len(problems) == len(expected), problems
    for reason in expected:
        assert any(reason in problem for problem in problems), (reason, problems)
