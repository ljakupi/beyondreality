"""End to end: `br run --offline` on Postgres, fake providers and the shipped config ($0).

This grows with the pipeline: each stage an M3 issue adds to `br run` gets its checks here.
"""

import re
from pathlib import Path

import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from brstudio.cli import app
from brstudio.contracts.script import Script
from brstudio.hashing import sha256_file

runner = CliRunner()

pytestmark = pytest.mark.usefixtures("isolated_config")

REPO = Path(__file__).resolve().parents[2]
BRAND = str(REPO / "brand" / "brand_bible.yaml")
RINGS = "What if Earth had rings"
FOLDER = "0001-what-if-earth-had-rings"


def _env(url: URL, library_root: Path) -> dict[str, str]:
    return {
        "BR_DATABASE_URL": url.render_as_string(hide_password=False),
        "BR_LIBRARY_ROOT": str(library_root),
    }


def _query(url: URL, sql: str) -> list[tuple[object, ...]]:
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.begin() as connection:
            return [tuple(row) for row in connection.execute(text(sql))]
    finally:
        engine.dispose()


def _run(url: URL, library: Path, *args: str) -> tuple[int, str, str]:
    result = runner.invoke(app, [*args, "--brand", BRAND], env=_env(url, library))
    return result.exit_code, result.stdout, result.stderr


def test_br_run_has_help() -> None:
    result = runner.invoke(app, ["run", "--help"])

    assert result.exit_code == 0, result.output
    # Rich colours help where the environment forces colour (as on CI), which splits option
    # names with escape codes. Drop them before matching.
    assert "--offline" in re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)


@pytest.mark.integration
@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["run", RINGS, "--minutes", "1.5", "--offline"], id="flag-after-command"),
        pytest.param(["--offline", "run", RINGS, "--minutes", "1.5"], id="global-flag"),
    ],
)
def test_br_run_offline_writes_the_script_with_its_artifact_row(
    fresh_database_migrated: URL, tmp_path: Path, args: list[str]
) -> None:
    library = tmp_path / "library"

    code, stdout, stderr = _run(fresh_database_migrated, library, *args)

    assert code == 0, stderr
    path = library / FOLDER / "script" / "script.v1.json"
    Script.model_validate_json(path.read_bytes())
    rows = _query(fresh_database_migrated, "SELECT kind, version, path, sha256 FROM artifacts")
    assert rows == [("script", 1, "script/script.v1.json", sha256_file(path))]
    assert "script/script.v1.json" in stdout


@pytest.mark.integration
def test_br_run_offline_prints_a_zero_cost_report(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    code, stdout, stderr = _run(
        fresh_database_migrated,
        tmp_path / "library",
        "run",
        RINGS,
        "--minutes",
        "1.5",
        "--offline",
    )

    assert code == 0, stderr
    assert "This run: 0 calls, $0.0000" in stdout
    assert "what-if-earth-had-rings: $0.0000 of $20.0000 spent (0.0%), 0 calls" in stdout


@pytest.mark.integration
def test_br_run_offline_again_reuses_the_saved_script(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    args = ("run", RINGS, "--minutes", "1.5", "--offline")
    _run(fresh_database_migrated, library, *args)

    code, stdout, stderr = _run(fresh_database_migrated, library, *args)

    assert code == 0, stderr
    assert "script: script/script.v1.json (reused)" in stdout
    assert "This run: 0 calls, $0.0000" in stdout
    versions = _query(fresh_database_migrated, "SELECT kind, version FROM artifacts")
    assert versions == [("script", 1)]


@pytest.mark.integration
def test_br_run_refuses_another_length_for_an_existing_production(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    _run(fresh_database_migrated, library, "run", RINGS, "--minutes", "1.5", "--offline")

    code, _, stderr = _run(
        fresh_database_migrated, library, "run", RINGS, "--minutes", "3", "--offline"
    )

    assert code == 1
    assert "is 1.5 minutes, not 3" in stderr


@pytest.mark.integration
def test_br_run_online_without_a_key_stops_before_any_call(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    code, _, stderr = _run(
        fresh_database_migrated, tmp_path / "library", "run", RINGS, "--minutes", "1.5"
    )

    assert code == 1
    assert "openai" in stderr.lower()
    assert _query(fresh_database_migrated, "SELECT count(*) FROM provider_calls") == [(0,)]
    assert _query(fresh_database_migrated, "SELECT count(*) FROM artifacts") == [(0,)]


def test_br_run_reports_an_unreadable_brand_bible(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["run", RINGS, "--minutes", "1.5", "--offline", "--brand", str(tmp_path / "none.yaml")],
        env={"BR_LIBRARY_ROOT": str(tmp_path / "library")},
    )

    assert result.exit_code == 1
    assert "brand bible" in result.stderr
