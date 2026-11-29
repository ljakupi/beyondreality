import io
import json
from collections.abc import Iterator

import pytest
import structlog

from brstudio.logging import LogFormat, LogLevel, configure_logging, get_logger, log_context


class _TtyStream(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def _reset_structlog() -> Iterator[None]:
    yield
    structlog.reset_defaults()
    structlog.contextvars.clear_contextvars()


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
