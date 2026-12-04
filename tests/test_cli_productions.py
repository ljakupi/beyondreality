"""`br new` and `br status` (#22)."""

from pathlib import Path

import pytest
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from brstudio.cli import app
from brstudio.library import PRODUCTION_SUBFOLDERS

runner = CliRunner()

pytestmark = pytest.mark.usefixtures("isolated_config")

RINGS = "What if Earth had rings"


def _env(url: URL, library_root: Path) -> dict[str, str]:
    return {
        "BR_DATABASE_URL": url.render_as_string(hide_password=False),
        "BR_LIBRARY_ROOT": str(library_root),
    }


def _query(url: URL, sql: str) -> list[tuple[object, ...]]:
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.begin() as connection:
            result = connection.execute(text(sql))
            return [tuple(row) for row in result] if result.returns_rows else []
    finally:
        engine.dispose()


@pytest.mark.parametrize("command", ["new", "status"])
def test_cli_production_commands_have_help(command: str) -> None:
    result = runner.invoke(app, [command, "--help"])

    assert result.exit_code == 0, result.output


@pytest.mark.integration
def test_cli_new_creates_the_rows_and_the_numbered_folder(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"

    result = runner.invoke(
        app, ["new", RINGS, "--minutes", "1.5"], env=_env(fresh_database_migrated, library)
    )

    assert result.exit_code == 0, result.output
    folder = library / "0001-what-if-earth-had-rings"
    assert sorted(p.name for p in folder.iterdir()) == sorted(PRODUCTION_SUBFOLDERS)
    assert str(folder) in result.stdout
    rows = _query(
        fresh_database_migrated,
        "SELECT p.slug, p.title, p.target_minutes, p.folder_number, i.title, i.pillar "
        "FROM productions p JOIN ideas i ON i.id = p.idea_id",
    )
    assert rows == [("what-if-earth-had-rings", RINGS, 1.5, 1, RINGS, "science")]


@pytest.mark.integration
def test_cli_new_takes_the_next_free_number(fresh_database_migrated: URL, tmp_path: Path) -> None:
    env = _env(fresh_database_migrated, tmp_path / "library")
    runner.invoke(app, ["new", "Moons of Mars", "--minutes", "8"], env=env)

    result = runner.invoke(app, ["new", RINGS, "--minutes", "1.5", "--pillar", "future"], env=env)

    assert result.exit_code == 0, result.output
    assert (tmp_path / "library" / "0002-what-if-earth-had-rings").is_dir()


@pytest.mark.integration
def test_cli_new_refuses_a_taken_slug(fresh_database_migrated: URL, tmp_path: Path) -> None:
    env = _env(fresh_database_migrated, tmp_path / "library")
    runner.invoke(app, ["new", RINGS, "--minutes", "1.5"], env=env)

    result = runner.invoke(app, ["new", RINGS, "--minutes", "3"], env=env)

    assert result.exit_code == 1
    assert "already exists" in result.stderr


@pytest.mark.integration
@pytest.mark.parametrize("slug", ["../escape", "/etc", "Rings"])
def test_cli_new_refuses_a_bad_slug(
    fresh_database_migrated: URL, tmp_path: Path, slug: str
) -> None:
    env = _env(fresh_database_migrated, tmp_path / "library")

    result = runner.invoke(app, ["new", RINGS, "--minutes", "1.5", "--slug", slug], env=env)

    assert result.exit_code == 1
    assert "slug" in result.stderr
    assert not (tmp_path / "escape").exists()
    assert _query(fresh_database_migrated, "SELECT count(*) FROM productions") == [(0,)]


@pytest.mark.parametrize("minutes", ["0", "-1", "nan", "inf"])
def test_cli_new_refuses_minutes_that_are_not_positive(minutes: str) -> None:
    result = runner.invoke(app, ["new", RINGS, "--minutes", minutes])

    assert result.exit_code == 2
    assert "minutes" in result.output


def test_cli_new_unreachable_database_exits_1_without_the_password(tmp_path: Path) -> None:
    env = {
        "BR_DATABASE_URL": "postgresql+psycopg://brstudio:hunter2@127.0.0.1:1/brstudio",
        "BR_LIBRARY_ROOT": str(tmp_path / "library"),
    }

    result = runner.invoke(app, ["new", RINGS, "--minutes", "1.5"], env=env)

    assert result.exit_code == 1
    assert "Postgres" in result.stderr
    assert "hunter2" not in result.output
    assert not (tmp_path / "library").exists()


@pytest.mark.integration
def test_cli_status_lists_the_production_and_its_artifacts(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    library = tmp_path / "library"
    env = _env(fresh_database_migrated, library)
    runner.invoke(app, ["new", RINGS, "--minutes", "1.5"], env=env)
    _query(
        fresh_database_migrated,
        "INSERT INTO artifacts (production_id, kind, version, schema_version, path, sha256) "
        f"SELECT id, 'script', v, '1.0', 'script/script.v' || v || '.json', '{'ab' * 32}' "
        "FROM productions, generate_series(1, 2) AS v",
    )

    result = runner.invoke(app, ["status", "what-if-earth-had-rings"], env=env)

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        f"what-if-earth-had-rings (#0001): {RINGS}",
        "  state: created, 1.5 minutes, budget $20.0000",
        f"  folder: {library / '0001-what-if-earth-had-rings'}",
        "  artifacts:",
        "    script v1 (schema 1.0)  script/script.v1.json  sha256 abababababab",
        "    script v2 (schema 1.0)  script/script.v2.json  sha256 abababababab",
        "  assets: 0",
    ]


@pytest.mark.integration
def test_cli_status_says_when_there_are_no_artifacts(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    env = _env(fresh_database_migrated, tmp_path / "library")
    runner.invoke(app, ["new", RINGS, "--minutes", "1.5"], env=env)

    result = runner.invoke(app, ["status", "what-if-earth-had-rings"], env=env)

    assert result.exit_code == 0, result.output
    assert "  artifacts: none yet" in result.stdout.splitlines()


@pytest.mark.integration
def test_cli_status_shows_a_production_without_a_folder(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    _query(
        fresh_database_migrated,
        "INSERT INTO productions (slug, title, target_minutes) VALUES ('smoke', 'Smoke', 1)",
    )

    result = runner.invoke(
        app, ["status", "smoke"], env=_env(fresh_database_migrated, tmp_path / "library")
    )

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[0] == "smoke: Smoke"
    assert "  folder: none" in result.stdout.splitlines()


@pytest.mark.integration
@pytest.mark.parametrize("slug", ["nope", "../0001-what-if-earth-had-rings"])
def test_cli_status_unknown_slug_exits_1(migrated_database: URL, tmp_path: Path, slug: str) -> None:
    result = runner.invoke(app, ["status", slug], env=_env(migrated_database, tmp_path))

    assert result.exit_code == 1
    assert "No production with slug" in result.stderr


@pytest.mark.integration
def test_cli_new_sets_the_budget_asked_for(fresh_database_migrated: URL, tmp_path: Path) -> None:
    env = _env(fresh_database_migrated, tmp_path / "library")

    result = runner.invoke(app, ["new", RINGS, "--minutes", "0.5", "--budget", "35.5"], env=env)
    status = runner.invoke(app, ["status", "what-if-earth-had-rings"], env=env)

    assert result.exit_code == 0, result.stderr
    assert "budget $35.5000" in status.stdout


@pytest.mark.parametrize("budget", ["-1", "lots", "nan", "inf", "1e8", "1e30"])
def test_cli_new_refuses_a_budget_that_isnt_an_amount(tmp_path: Path, budget: str) -> None:
    result = runner.invoke(
        app,
        ["new", RINGS, "--minutes", "0.5", "--budget", budget],
        env={"BR_LIBRARY_ROOT": str(tmp_path / "library")},
    )

    assert result.exit_code == 2
    assert "must be an amount in US dollars, 0 or more" in result.stderr


@pytest.mark.integration
def test_cli_new_stores_a_negative_zero_budget_as_zero(
    fresh_database_migrated: URL, tmp_path: Path
) -> None:
    env = _env(fresh_database_migrated, tmp_path / "library")

    runner.invoke(app, ["new", RINGS, "--minutes", "0.5", "--budget", "-0"], env=env)

    assert _query(fresh_database_migrated, "SELECT budget_usd::text FROM productions") == [
        ("0.0000",)
    ]
