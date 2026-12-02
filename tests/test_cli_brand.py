"""`br brand check`."""

import shutil
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from brstudio.cli import app

REPO = Path(__file__).resolve().parents[1]
COMMITTED = REPO / "brand" / "brand_bible.yaml"
BROKEN = REPO / "tests" / "fixtures" / "brand" / "broken_brand_bible.yaml"

runner = CliRunner()
pytestmark = pytest.mark.usefixtures("isolated_config")


def _with_placeholder_voices(tmp_path: Path) -> Path:
    """The committed brand bible and its files, with both voices back to placeholders."""
    folder = tmp_path / "brand"
    shutil.copytree(COMMITTED.parent, folder)
    bible = folder / COMMITTED.name
    data = yaml.safe_load(bible.read_text())
    data["narrator"]["primary"]["voice_id"] = "placeholder-primary"
    data["narrator"]["backup"]["voice_id"] = "placeholder-backup"
    bible.write_text(yaml.safe_dump(data, sort_keys=False))
    return bible


def test_cli_brand_check_passes_on_the_committed_bible_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(REPO)

    result = runner.invoke(app, ["brand", "check"])

    assert result.exit_code == 0
    assert result.stdout == "brand/brand_bible.yaml is a valid brand bible (schema 1.1).\n"


def test_cli_brand_check_warns_about_placeholder_voices_and_still_passes(tmp_path: Path) -> None:
    bible = _with_placeholder_voices(tmp_path)

    result = runner.invoke(app, ["brand", "check", str(bible)])

    assert result.exit_code == 0  # placeholders are warnings, not errors (user decision on #9)
    warnings = result.stderr.splitlines()
    assert [line.split(" (")[0] for line in warnings] == [
        "warning: the narrator primary voice is a placeholder",
        "warning: the narrator backup voice is a placeholder",
    ]


def test_cli_brand_check_fails_on_the_broken_fixture_listing_each_problem() -> None:
    result = runner.invoke(app, ["brand", "check", str(BROKEN)])

    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"br: {BROKEN} is not a valid brand bible:",
        "  - narrator: the backup voice must differ from the primary voice",
        "  - look: title style 'chapter' uses color 'gold', not in palette",
        "  - pillars: the mix must list every pillar once: science, future, history",
    ]


def test_cli_brand_check_fails_when_the_lut_is_missing(tmp_path: Path) -> None:
    bible = tmp_path / "brand_bible.yaml"
    shutil.copy(COMMITTED, bible)

    result = runner.invoke(app, ["brand", "check", str(bible)])

    assert result.exit_code == 1
    assert result.stderr.splitlines()[-2:] == [
        f"br: {bible} refers to files that don't exist:",
        f"  - look.lut: {tmp_path / 'br_cinematic.cube'} not found",
    ]


def test_cli_brand_check_fails_on_a_yaml_error(tmp_path: Path) -> None:
    bible = tmp_path / "brand_bible.yaml"
    bible.write_text("audio: [unclosed\n")

    result = runner.invoke(app, ["brand", "check", str(bible)])

    assert result.exit_code == 1
    assert result.stderr.splitlines()[1].startswith("  - line ")


def test_cli_brand_check_missing_file_is_a_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["brand", "check", str(tmp_path / "nope.yaml")])

    assert result.exit_code == 2


def test_cli_brand_check_does_not_need_settings() -> None:
    result = runner.invoke(app, ["brand", "check", str(COMMITTED)], env={"BR_LOG_LEVEL": "X"})

    assert result.exit_code == 0
