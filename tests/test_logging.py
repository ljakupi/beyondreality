import io
import json
import logging

import pytest

from brstudio.logging import (
    LogFormat,
    LogLevel,
    configure_logging,
    get_logger,
    log_context,
    rehearsal,
    resolve_log_options,
)


class _TtyStream(io.StringIO):
    def isatty(self) -> bool:
        return True


def _json_lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_json_log_contains_bound_context() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with log_context(production_id="prod-1", stage="script", attempt=2):
        get_logger().info("stage.started")

    [line] = _json_lines(stream)
    assert line["production_id"] == "prod-1"
    assert line["stage"] == "script"
    assert line["attempt"] == 2


def test_json_log_has_event_level_and_utc_timestamp() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    get_logger().warning("disk.low", free_gb=3)

    [line] = _json_lines(stream)
    assert line["event"] == "disk.low"
    assert line["level"] == "warning"
    assert line["free_gb"] == 3
    assert str(line["timestamp"]).endswith("Z")


def test_log_context_unbinds_after_block() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with log_context(production_id="prod-1"):
        pass
    get_logger().info("after")

    [line] = _json_lines(stream)
    assert "production_id" not in line


def test_log_context_skips_keys_not_given() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with log_context(stage="research"):
        get_logger().info("event")

    [line] = _json_lines(stream)
    assert "attempt" not in line


def test_log_level_filters_lower_levels() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.WARNING, LogFormat.JSON, stream=stream)

    get_logger().info("hidden")

    assert stream.getvalue() == ""


def test_auto_format_writes_json_when_not_a_tty() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.AUTO, stream=stream)

    get_logger().info("event")

    assert _json_lines(stream)[0]["event"] == "event"


def test_auto_format_writes_console_on_a_tty() -> None:
    stream = _TtyStream()
    configure_logging(LogLevel.INFO, LogFormat.AUTO, stream=stream)

    get_logger().info("event")

    with pytest.raises(json.JSONDecodeError):
        json.loads(stream.getvalue())


def test_stdlib_log_records_are_rendered_as_json() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with log_context(stage="script"):
        logging.getLogger("httpx").info("request sent")

    [line] = _json_lines(stream)
    assert {
        "event": "request sent",
        "logger": "httpx",
        "level": "info",
        "stage": "script",
    }.items() <= (line.items())


def test_stdlib_log_records_respect_the_level() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.WARNING, LogFormat.JSON, stream=stream)

    logging.getLogger("httpx").info("hidden")

    assert stream.getvalue() == ""


def test_configure_logging_twice_keeps_one_stdlib_handler() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=io.StringIO())
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    logging.getLogger("httpx").info("once")

    assert len(_json_lines(stream)) == 1


@pytest.mark.parametrize(
    ("verbose", "log_json", "expected"),
    [
        (False, False, (LogLevel.WARNING, LogFormat.CONSOLE)),
        (True, False, (LogLevel.DEBUG, LogFormat.CONSOLE)),
        (False, True, (LogLevel.WARNING, LogFormat.JSON)),
        (True, True, (LogLevel.DEBUG, LogFormat.JSON)),
    ],
)
def test_resolve_log_options_flags_override_settings(
    verbose: bool, log_json: bool, expected: tuple[LogLevel, LogFormat]
) -> None:
    resolved = resolve_log_options(
        LogLevel.WARNING, LogFormat.CONSOLE, verbose=verbose, log_json=log_json
    )

    assert resolved == expected


# --- Tracebacks never show local variables (they can hold a revealed API key) -------

_KEY = "sk-test-0123456789abcdef"


def _call_with_key() -> None:
    headers = {"Authorization": f"Bearer {_KEY}"}
    raise RuntimeError(f"request failed ({len(headers)} headers)")


@pytest.mark.parametrize("fmt", [LogFormat.JSON, LogFormat.CONSOLE])
def test_logged_traceback_hides_local_variables(fmt: LogFormat) -> None:
    out = io.StringIO()
    configure_logging(LogLevel.INFO, fmt, stream=out)

    try:
        _call_with_key()
    except RuntimeError:
        get_logger().exception("provider.failed")

    assert "request failed" in out.getvalue()
    assert _KEY not in out.getvalue()


@pytest.mark.parametrize("fmt", [LogFormat.JSON, LogFormat.CONSOLE])
def test_stdlib_logged_traceback_hides_local_variables(fmt: LogFormat) -> None:
    out = io.StringIO()
    configure_logging(LogLevel.INFO, fmt, stream=out)

    try:
        _call_with_key()
    except RuntimeError:
        logging.getLogger("httpx").exception("request.failed")

    assert "request failed" in out.getvalue()
    assert _KEY not in out.getvalue()


def test_console_traceback_off_a_terminal_has_no_colour_codes() -> None:
    out = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.CONSOLE, stream=out)

    try:
        _call_with_key()
    except RuntimeError:
        get_logger().exception("provider.failed")

    assert "request failed" in out.getvalue()
    assert "\x1b[" not in out.getvalue()


def test_rehearsal_hides_info_and_warnings_unless_debugging() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with rehearsal():
        get_logger().info("production.created")
        get_logger().warning("stage.gate_failed")
        get_logger().error("stage.crashed")

    [line] = _json_lines(stream)
    assert (line["event"], line["dry_run"]) == ("stage.crashed", True)


def test_rehearsal_lines_show_when_debugging_and_say_dry_run() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.DEBUG, LogFormat.JSON, stream=stream)

    with rehearsal():
        get_logger().info("production.created")

    [line] = _json_lines(stream)
    assert (line["event"], line["dry_run"]) == ("production.created", True)


def test_logging_after_a_rehearsal_is_unchanged() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with rehearsal():
        pass
    get_logger().info("run.started")

    [line] = _json_lines(stream)
    assert line["event"] == "run.started"
    assert "dry_run" not in line


def test_rehearsal_hides_a_stdlib_warning_without_raising() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with rehearsal():
        logging.getLogger("sqlalchemy.pool").warning("pool overflow")

    assert stream.getvalue() == ""


def test_rehearsal_shows_a_stdlib_error_marked_dry_run() -> None:
    stream = io.StringIO()
    configure_logging(LogLevel.INFO, LogFormat.JSON, stream=stream)

    with rehearsal():
        logging.getLogger("sqlalchemy.pool").error("connection lost")

    [line] = _json_lines(stream)
    assert (line["event"], line["dry_run"]) == ("connection lost", True)
