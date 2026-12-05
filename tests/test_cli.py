import json
import re
from pathlib import Path

import keyring
import pytest
import typer
from sqlalchemy import URL, create_engine, text
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from brstudio import __version__
from brstudio.cli import _Invocation, app, main
from brstudio.config.secrets import SERVICE, SecretName
from brstudio.config.settings import Settings
from brstudio.contracts.registry import ARTIFACTS
from brstudio.contracts.samples import sample_path
from brstudio.contracts.schemas import find_drift, render_schemas
from brstudio.doctor.base import CheckRegistry, CheckResult, Status
from brstudio.logging import get_logger
from tests.db_fixtures import ThrowawayDatabase
from tests.fakes.keyring import InMemoryKeyring, unavailable_keyring

runner = CliRunner()


pytestmark = pytest.mark.usefixtures("isolated_config")


def test_cli_help_exits_zero() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "Usage" in result.output


def test_cli_has_no_topic_specific_sketch_command() -> None:
    # `br sketch rings` (#149) served one topic; br holds nothing specific to one film (#152).
    result = runner.invoke(app, ["sketch", "--help"])

    assert result.exit_code != 0


def test_cli_version_prints_package_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == f"br {__version__}"


def test_cli_without_arguments_shows_help() -> None:
    result = runner.invoke(app, [])

    assert "Usage" in result.output


def test_cli_without_arguments_exits_with_usage_error() -> None:
    result = runner.invoke(app, [])

    assert result.exit_code == 2  # click's no_args_is_help: help, then a usage-error exit


@pytest.mark.parametrize(
    "args",
    [
        ["--help"],
        ["config", "--help"],
        ["config", "show", "--help"],
        ["secrets", "--help"],
        ["secrets", "status", "--help"],
        ["secrets", "set", "--help"],
        ["cost", "--help"],
        ["doctor", "--help"],
        ["validate", "--help"],
        ["brand", "--help"],
        ["brand", "check", "--help"],
        ["export-schemas", "--help"],
    ],
)
def test_cli_help_works_with_invalid_settings(args: list[str]) -> None:
    result = runner.invoke(app, args, env={"BR_LOG_LEVEL": "LOUD"})

    assert result.exit_code == 0


def test_cli_verbose_writes_debug_logs_to_stderr() -> None:
    result = runner.invoke(app, ["-v", "--log-json", "config", "show"])

    events = [json.loads(line) for line in result.stderr.splitlines()]
    assert {"event": "settings.loaded", "level": "debug"}.items() <= events[0].items()


def test_cli_without_verbose_hides_debug_logs() -> None:
    result = runner.invoke(app, ["--log-json", "config", "show"])

    assert result.stderr == ""


def test_cli_config_show_prints_every_setting() -> None:
    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 0
    shown = {line.split("=", 1)[0] for line in result.stdout.splitlines()}
    assert shown == {f"BR_{name.upper()}" for name in Settings.model_fields}


def test_cli_config_show_reflects_env_override() -> None:
    result = runner.invoke(app, ["config", "show"], env={"BR_OFFLINE": "1"})

    assert "BR_OFFLINE=true" in result.stdout.splitlines()


def test_cli_config_show_masks_database_password() -> None:
    url = "postgresql+psycopg://brstudio:hunter2@localhost:5432/brstudio"

    result = runner.invoke(app, ["config", "show"], env={"BR_DATABASE_URL": url})

    assert "hunter2" not in result.output


def test_cli_invalid_setting_exits_2_with_message() -> None:
    result = runner.invoke(app, ["config", "show"], env={"BR_LOG_LEVEL": "LOUD"})

    assert result.exit_code == 2
    assert "BR_LOG_LEVEL" in result.stderr
    assert "Traceback" not in result.output


@pytest.mark.parametrize("flags", [["--verbose"], ["-v"], ["--log-json"], ["-v", "--log-json"]])
def test_cli_global_logging_flags_are_accepted(flags: list[str]) -> None:
    result = runner.invoke(app, [*flags, "config", "show"])

    assert result.exit_code == 0


@pytest.mark.parametrize("log_json", [False, True])
def test_cli_callback_sends_logs_to_stderr_before_settings_load(
    capsys: pytest.CaptureFixture[str], log_json: bool
) -> None:
    ctx = typer.Context(typer.main.get_command(app))

    main(ctx, verbose=False, log_json=log_json)
    get_logger().info("early.event")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "early.event" in captured.err


# --- br secrets ---------------------------------------------------------------------

KEY = "sk-test-0123456789abcdef"


def test_cli_secrets_status_lists_every_name_as_missing() -> None:
    result = runner.invoke(app, ["secrets", "status"])

    assert result.exit_code == 0
    assert set(result.stdout.splitlines()) == {f"{name}: missing" for name in SecretName}


def test_cli_secrets_status_shows_a_stored_key_as_present(fake_keyring: InMemoryKeyring) -> None:
    fake_keyring.set_password(SERVICE, "openai", KEY)

    result = runner.invoke(app, ["secrets", "status"])

    assert "openai: present" in result.stdout.splitlines()


def test_cli_secrets_status_never_prints_a_value(fake_keyring: InMemoryKeyring) -> None:
    for name in SecretName:
        fake_keyring.set_password(SERVICE, name.value, KEY)

    result = runner.invoke(app, ["-v", "secrets", "status"])

    assert KEY not in result.output


def test_cli_secrets_set_stores_the_prompted_key(fake_keyring: InMemoryKeyring) -> None:
    result = runner.invoke(app, ["secrets", "set", "anthropic"], input=f"  {KEY}  \n")

    assert result.exit_code == 0
    assert fake_keyring.passwords == {(SERVICE, "anthropic"): KEY}


def test_cli_secrets_set_never_echoes_the_key() -> None:
    result = runner.invoke(app, ["-v", "secrets", "set", "openai"], input=f"{KEY}\n")

    assert "Stored the openai key" in result.stdout
    assert KEY not in result.output


def test_cli_secrets_set_says_when_it_replaces_a_key(fake_keyring: InMemoryKeyring) -> None:
    fake_keyring.set_password(SERVICE, "openai", "sk-old")

    result = runner.invoke(app, ["secrets", "set", "openai"], input=f"{KEY}\n")

    assert "Replaced the openai key" in result.stdout


def test_cli_secrets_set_rejects_a_blank_key(fake_keyring: InMemoryKeyring) -> None:
    result = runner.invoke(app, ["secrets", "set", "openai"], input="   \n")

    assert result.exit_code == 1
    assert fake_keyring.passwords == {}


def test_cli_secrets_set_rejects_an_unknown_name() -> None:
    result = runner.invoke(app, ["secrets", "set", "github"], input=f"{KEY}\n")

    assert result.exit_code == 2


def test_cli_secrets_reports_a_keychain_failure_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Undone before the fake_keyring guard checks the backend at teardown.
    monkeypatch.setattr(keyring.core, "_keyring_backend", unavailable_keyring())

    result = runner.invoke(app, ["secrets", "status"])

    assert result.exit_code == 1
    assert "Keychain" in result.stderr
    assert "Traceback" not in result.output


def test_cli_crash_output_never_shows_local_variables() -> None:
    assert app.pretty_exceptions_show_locals is False


# --- br cost ------------------------------------------------------------------------


def _url(url: URL) -> str:
    return url.render_as_string(hide_password=False)


def _seed(url: URL, statements: list[str]) -> None:
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))
    finally:
        engine.dispose()


RINGS = "INSERT INTO productions (slug, title, target_minutes) VALUES ('rings', 'Rings', 1.5)"


def _call(provider: str, model: str, cost: str) -> str:
    return (
        "INSERT INTO provider_calls (production_id, provider, model, request_hash, status, "
        f"cost_usd, cost_source) SELECT id, '{provider}', '{model}', '{'d' * 64}', 'succeeded', "
        f"{cost}, 'reported' FROM productions WHERE slug = 'rings'"
    )


@pytest.mark.integration
def test_cli_cost_prints_zero_for_a_production_without_calls(
    fresh_database_migrated: URL,
) -> None:
    _seed(fresh_database_migrated, [RINGS])

    result = runner.invoke(
        app, ["cost", "rings"], env={"BR_DATABASE_URL": _url(fresh_database_migrated)}
    )

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == ["rings: $0.0000 of $20.0000 spent (0.0%), 0 calls"]


@pytest.mark.integration
def test_cli_cost_lists_spending_per_provider_and_model(fresh_database_migrated: URL) -> None:
    _seed(
        fresh_database_migrated,
        [
            RINGS,
            _call("openai", "gpt-a", "0.1000"),
            _call("openai", "gpt-a", "0.2000"),
            _call("higgsfield", "kling", "4.5000"),
        ],
    )

    result = runner.invoke(
        app, ["cost", "rings"], env={"BR_DATABASE_URL": _url(fresh_database_migrated)}
    )

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        "rings: $4.8000 of $20.0000 spent (24.0%), 3 calls",
        "  higgsfield kling: 1 call, $4.5000",
        "  openai gpt-a: 2 calls, $0.3000",
    ]


@pytest.mark.integration
def test_cli_cost_unknown_slug_exits_1(migrated_database: URL) -> None:
    result = runner.invoke(app, ["cost", "nope"], env={"BR_DATABASE_URL": _url(migrated_database)})

    assert result.exit_code == 1
    assert "No production with slug 'nope'" in result.stderr


@pytest.mark.integration
def test_cli_cost_on_an_unmigrated_database_says_to_migrate(
    fresh_database: ThrowawayDatabase,
) -> None:
    with fresh_database() as url:
        result = runner.invoke(app, ["cost", "rings"], env={"BR_DATABASE_URL": _url(url)})

    assert result.exit_code == 1
    assert "uv run alembic upgrade head" in result.stderr
    assert "Traceback" not in result.output


def test_cli_cost_unreachable_database_exits_1_without_the_password() -> None:
    url = "postgresql+psycopg://brstudio:hunter2@127.0.0.1:1/brstudio"

    result = runner.invoke(app, ["cost", "rings"], env={"BR_DATABASE_URL": url})

    assert result.exit_code == 1
    assert "Postgres" in result.stderr
    assert "hunter2" not in result.output
    assert "Traceback" not in result.output


# --- br doctor ----------------------------------------------------------------------


class _Fixed:
    def __init__(self, name: str, status: Status, hint: str | None = None) -> None:
        self.name = name
        self.result = CheckResult(name, status, f"{name} detail", hint)

    async def run(self) -> CheckResult:
        return self.result


def _use_checks(monkeypatch: pytest.MonkeyPatch, *checks: _Fixed) -> None:
    monkeypatch.setattr(
        "brstudio.cli.builtin_checks", lambda settings, store, http: CheckRegistry(checks)
    )


def test_cli_doctor_exits_0_when_only_keys_are_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_checks(
        monkeypatch,
        _Fixed("ffmpeg", Status.OK),
        _Fixed("openai key", Status.WARN, "uv run br secrets set openai"),
    )

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0, result.output
    assert "uv run br secrets set openai" in result.stdout


def test_cli_doctor_exits_1_on_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_checks(monkeypatch, _Fixed("ffmpeg", Status.FAIL), _Fixed("python", Status.OK))

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 1


def test_cli_doctor_prints_a_row_per_check_and_a_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_checks(
        monkeypatch,
        _Fixed("python", Status.OK),
        _Fixed("openai key", Status.WARN, "uv run br secrets set openai"),
        _Fixed("ffmpeg", Status.FAIL, "brew install ffmpeg"),
    )

    result = runner.invoke(app, ["doctor"])

    assert result.stdout.splitlines() == [
        "python      OK    python detail",
        "openai key  WARN  openai key detail",
        "                  fix: uv run br secrets set openai",
        "ffmpeg      FAIL  ffmpeg detail",
        "                  fix: brew install ffmpeg",
        "",
        "1 failed, 1 warning, 1 ok",
    ]


def test_cli_doctor_counts_skipped_checks_without_a_fix_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_checks(
        monkeypatch,
        _Fixed("python", Status.OK),
        _Fixed("openai auth", Status.SKIP, "never shown"),
    )

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert result.stdout.splitlines() == [
        "python       OK    python detail",
        "openai auth  SKIP  openai auth detail",
        "",
        "0 failed, 0 warnings, 1 ok, 1 skipped",
    ]


def test_cli_doctor_json_lists_every_check(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_checks(
        monkeypatch,
        _Fixed("python", Status.OK),
        _Fixed("openai key", Status.WARN, "uv run br secrets set openai"),
    )

    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "ok": True,
        "checks": [
            {"name": "python", "status": "ok", "detail": "python detail", "hint": None},
            {
                "name": "openai key",
                "status": "warn",
                "detail": "openai key detail",
                "hint": "uv run br secrets set openai",
            },
        ],
    }


def test_cli_doctor_json_is_not_ok_after_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_checks(monkeypatch, _Fixed("ffmpeg", Status.FAIL))

    result = runner.invoke(app, ["doctor", "--json"])

    assert (result.exit_code, json.loads(result.stdout)["ok"]) == (1, False)


def test_cli_doctor_without_ffmpeg_on_path_fails(tmp_path: Path) -> None:
    env = {
        "PATH": str(tmp_path),
        "BR_DATABASE_URL": "postgresql+psycopg://brstudio:hunter2@127.0.0.1:1/brstudio",
    }

    result = runner.invoke(app, ["doctor", "--json"], env=env)

    checks = {check["name"]: check for check in json.loads(result.stdout)["checks"]}
    assert result.exit_code == 1
    assert (checks["ffmpeg"]["status"], checks["ffmpeg"]["detail"]) == ("fail", "not found on PATH")
    assert "hunter2" not in result.output


# --- br validate, br export-schemas -------------------------------------------------

CONTRACT_FIXTURES = Path(__file__).parent / "fixtures" / "contracts"


def test_cli_validate_accepts_the_valid_fixture() -> None:
    path = sample_path("gate_result")

    result = runner.invoke(app, ["validate", "gate_result", str(path)])

    assert result.exit_code == 0
    assert result.stdout == f"{path} is a valid gate_result (schema 1.0).\n"


def test_cli_validate_rejects_the_invalid_fixture_with_one_line_per_error() -> None:
    path = CONTRACT_FIXTURES / "gate_result.invalid.json"

    result = runner.invoke(app, ["validate", "gate_result", str(path)])

    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"br: {path} is not a valid gate_result (schema 1.0):",
        "  - scores.Hook Strength.[key]: String should match pattern '^[a-z][a-z0-9_]*$'",
        "  - verdict: Extra inputs are not permitted",
    ]


def test_cli_validate_reports_a_cross_field_rule_without_the_value_error_prefix(
    tmp_path: Path,
) -> None:
    path = tmp_path / "gate.json"
    fields = {"schema_version": "1.0", "passed": True, "scores": {}, "feedback": []}
    path.write_text(json.dumps(fields | {"escalate": True}))

    result = runner.invoke(app, ["validate", "gate_result", str(path)])

    assert result.stderr.splitlines()[1:] == ["  - (whole file): a passed gate can't escalate"]


def test_cli_validate_reports_malformed_json(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text('{"passed": ')

    result = runner.invoke(app, ["validate", "gate_result", str(path)])

    assert result.exit_code == 1
    assert "Invalid JSON" in result.stderr


def test_cli_validate_unknown_kind_is_a_usage_error() -> None:
    path = sample_path("gate_result")

    result = runner.invoke(app, ["validate", "dossier_v9", str(path)], env={"COLUMNS": "200"})

    assert result.exit_code == 2
    # Typer's error panel wraps long messages, and Rich colours it where the environment forces
    # colour (as on CI). Drop the colour codes, borders and line breaks before matching.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    text = " ".join(plain.replace("│", " ").split())
    known = ", ".join(sorted(ARTIFACTS))
    assert f"Unknown artifact kind 'dossier_v9'. Known: {known}" in text


def test_cli_validate_missing_file_is_a_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["validate", "gate_result", str(tmp_path / "nope.json")])

    assert result.exit_code == 2


def test_cli_validate_does_not_need_settings() -> None:
    path = sample_path("gate_result")

    result = runner.invoke(app, ["validate", "gate_result", str(path)], env={"BR_LOG_LEVEL": "X"})

    assert result.exit_code == 0


def test_cli_export_schemas_writes_every_schema(tmp_path: Path) -> None:
    result = runner.invoke(app, ["export-schemas", str(tmp_path)])

    assert result.exit_code == 0
    assert not find_drift(render_schemas(), tmp_path)
    assert result.stdout.splitlines() == [f"wrote {tmp_path / name}" for name in render_schemas()]


def test_cli_export_schemas_says_when_nothing_changed(tmp_path: Path) -> None:
    runner.invoke(app, ["export-schemas", str(tmp_path)])

    result = runner.invoke(app, ["export-schemas", str(tmp_path)])

    assert result.stdout == f"{tmp_path} is up to date.\n"


def test_cli_export_schemas_is_hidden_from_help() -> None:
    result = runner.invoke(app, ["--help"])

    assert "export-schemas" not in result.stdout


def test_cli_offline_flag_turns_offline_mode_on() -> None:
    result = runner.invoke(app, ["--offline", "config", "show"])

    assert result.exit_code == 0, result.output
    assert "BR_OFFLINE=true" in result.stdout.splitlines()


def test_cli_without_offline_flag_keeps_the_configured_mode() -> None:
    result = runner.invoke(app, ["config", "show"])

    assert "BR_OFFLINE=false" in result.stdout.splitlines()


@pytest.mark.usefixtures("isolated_config")
@pytest.mark.parametrize("loaded_first", [False, True], ids=["before-load", "after-load"])
def test_invocation_force_offline_holds_whether_or_not_settings_were_loaded(
    loaded_first: bool,
) -> None:
    invocation = _Invocation(verbose=False, log_json=False)
    if loaded_first:
        invocation.load()

    invocation.force_offline()

    assert invocation.load().offline
