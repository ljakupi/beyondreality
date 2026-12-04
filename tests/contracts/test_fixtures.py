"""Every contract has a packaged valid sample and an invalid fixture, each behaving as named."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import validation_problems
from brstudio.contracts.registry import ARTIFACTS
from brstudio.contracts.samples import SAMPLES_DIR, load_sample, sample_path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contracts"


def _fixtures(suffix: str) -> list[Path]:
    """`<kind>.<suffix>.json` and `<kind>.<suffix>.<case>.json`, and nothing else."""
    return sorted({*FIXTURES.glob(f"*.{suffix}.json"), *FIXTURES.glob(f"*.{suffix}.*.json")})


@pytest.mark.parametrize("kind", ARTIFACTS)
def test_fixtures_exist_for_every_kind(kind: str) -> None:
    assert sample_path(kind).is_file()
    assert (FIXTURES / f"{kind}.invalid.json").is_file()


@pytest.mark.parametrize("kind", ARTIFACTS)
def test_sample_validates(kind: str) -> None:
    sample = load_sample(ARTIFACTS[kind])

    assert sample.kind == kind


def test_samples_folder_holds_only_known_kinds() -> None:
    assert {path.stem for path in SAMPLES_DIR.glob("*.json")} == set(ARTIFACTS)


def test_no_valid_fixture_is_left_in_tests() -> None:
    assert _fixtures("valid") == []


# Why each invalid fixture fails, by file name: one text per problem it must report, and no other
# problems, so a fixture can't pass for an unrelated reason after a contract changes. A kind may
# have extra invalid fixtures named `<kind>.invalid.<case>.json`.
INVALID_BECAUSE: dict[str, tuple[str, ...]] = {
    "alignment.invalid.json": ("starts at 0.6 s, before word 1 ends at 0.7 s",),
    "asset_ref.invalid.json": ("a video needs an fps",),
    "visuals.invalid.json": ("duplicate shot id 'sh1'",),
    "keyframes.invalid.json": (
        "look: String should match pattern",
        "shots.0.keyframe.path: String should match pattern",
        "shots.0.keyframe.sha256: String should match pattern",
        "shots.0.seed: Input should be greater than or equal to 0",
    ),
    "narration.invalid.json": ("a gap of 0.5 s between track 'hook' (ends 1 s) and track 'ch1'",),
    "brand_bible.invalid.json": (
        "narrator: the backup voice must differ from the primary voice",
        "look.lut: String should match pattern",
        "look.palette.text: String should match pattern",
        "pillars: the pillar shares must add up to 1",
    ),
    "dossier.invalid.json": ("claim 'c2' cites unknown source 's9'",),
    "edit_plan.invalid.json": ("v1 clips 'sh1' (ends 4.2 s) and 'sh2' (starts 4 s) overlap by",),
    "edit_plan.invalid.gap.json": ("v1 has a gap of 0.3 s between 'sh1' (ends 4.2 s)",),
    "edit_plan.invalid.negative_duration.json": (
        "clip 'sh2' must end after it starts: in_s 6 s, out_s 1 s",
    ),
    "edit_plan.invalid.export_range.json": (
        "export 'short_01' ends at 20 s, after the film ends at 14 s",
    ),
    "fact_check_report.invalid.json": ("claim 'c1' is checked more than once",),
    "gate_result.invalid.json": (
        "scores.Hook Strength.[key]: String should match pattern",
        "verdict: Extra inputs are not permitted",
    ),
    "packaging.invalid.json": ("chapter 'Our sky, changed' at 10.0 s must start after 15.0 s",),
    "music.invalid.json": ("bed 'outro' starts at 90 s, before 'bed' ends at 92 s",),
    "qc_report.invalid.json": ("shots are flagged but every check passed",),
    "render.invalid.json": ("the render must be directly in renders/, not at 'video/master.mp4'",),
    "script.invalid.json": ("duplicate line id 'ch1-l1'",),
    "sound_plan.invalid.json": ("music cue 'm2' starts at 40.0 s, before 'm1' ends at 45.0 s",),
    "storyboard.invalid.json": ("shot 'sh4' returns to line 'h1' after the narration moved on",),
}


def test_every_invalid_fixture_says_why_it_fails() -> None:
    assert set(INVALID_BECAUSE) == {path.name for path in _fixtures("invalid")}


@pytest.mark.parametrize("path", _fixtures("invalid"), ids=lambda p: p.name)
def test_invalid_fixture_is_rejected_for_its_stated_reasons(path: Path) -> None:
    kind = path.name.split(".")[0]

    with pytest.raises(ValidationError) as caught:
        ARTIFACTS[kind].model_validate_json(path.read_bytes())

    problems = validation_problems(caught.value)
    expected = INVALID_BECAUSE[path.name]
    assert len(problems) == len(expected), problems
    for reason in expected:
        assert any(reason in problem for problem in problems), (reason, problems)
