"""Structured logging: one structlog setup and a production/stage/attempt context binder."""

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from typing import TextIO, cast

import structlog
from structlog.typing import FilteringBoundLogger, Processor


class LogLevel(StrEnum):
    """The log levels a user can choose."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class LogFormat(StrEnum):
    """How log lines are rendered: `auto` is console on a terminal and JSON otherwise."""

    AUTO = "auto"
    CONSOLE = "console"
    JSON = "json"


STDLIB_HANDLER_NAME = "brstudio"
# The context key a rehearsal (a dry run on the fakes) binds to every line it logs.
REHEARSAL_KEY = "dry_run"


def _renderers(as_json: bool, colors: bool) -> list[Processor]:
    """The final processors: structured tracebacks and JSON, or a readable console line.

    Tracebacks never include local variables: a frame's locals can hold a revealed API key.
    """
    if as_json:
        tracebacks = structlog.processors.ExceptionRenderer(
            structlog.tracebacks.ExceptionDictTransformer(show_locals=False)
        )
        return [tracebacks, structlog.processors.JSONRenderer()]
    formatter = structlog.dev.RichTracebackFormatter(
        show_locals=False, color_system="truecolor" if colors else None
    )
    return [structlog.dev.ConsoleRenderer(colors=colors, exception_formatter=formatter)]


def _shared_processors(level: int = logging.INFO) -> list[Processor]:
    """Context, level and UTC timestamp, added to structlog events and stdlib records alike.

    A rehearsal's lines below ERROR are shown only when debugging (`level` is DEBUG).
    """
    return [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        _quiet_rehearsals(level),
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]


def _quiet_rehearsals(level: int) -> Processor:
    """Drop a rehearsal's lines below ERROR unless `level` lets debug lines through."""

    def quiet(
        logger: object, method_name: str, event_dict: structlog.typing.EventDict
    ) -> structlog.typing.EventDict:
        if level > logging.DEBUG and event_dict.get(REHEARSAL_KEY) is True:
            name = str(event_dict.get("level", method_name)).upper()
            if logging.getLevelNamesMapping().get(name, logging.ERROR) < logging.ERROR:
                raise structlog.DropEvent
        return event_dict

    return quiet


def _route_stdlib_logging(level: int, renderers: list[Processor], out: TextIO) -> None:
    """Render stdlib records (httpx, SQLAlchemy, Alembic) like our own events, same stream."""
    handler = logging.StreamHandler(out)
    handler.set_name(STDLIB_HANDLER_NAME)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=[structlog.stdlib.add_logger_name, *_shared_processors(level)],
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, *renderers],
        )
    )
    root = logging.getLogger()
    for old in [h for h in root.handlers if h.get_name() == STDLIB_HANDLER_NAME]:
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(level)


def configure_logging(level: LogLevel, fmt: LogFormat, stream: TextIO | None = None) -> None:
    """Configure logging once at startup. Logs go to stderr so stdout stays for command output."""
    out = stream if stream is not None else sys.stderr
    is_tty = out.isatty()
    as_json = fmt is LogFormat.JSON or (fmt is LogFormat.AUTO and not is_tty)
    numeric_level = logging.getLevelNamesMapping()[level.value]
    renderers = _renderers(as_json, colors=is_tty)
    structlog.configure(
        processors=[*_shared_processors(numeric_level), *renderers],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(file=out),
        cache_logger_on_first_use=False,
    )
    _route_stdlib_logging(numeric_level, renderers, out)


def resolve_log_options(
    level: LogLevel, fmt: LogFormat, *, verbose: bool, log_json: bool
) -> tuple[LogLevel, LogFormat]:
    """Apply the CLI's --verbose and --log-json overrides to the configured level and format."""
    return (LogLevel.DEBUG if verbose else level, LogFormat.JSON if log_json else fmt)


def get_logger(**initial_values: object) -> FilteringBoundLogger:
    """A structured logger, optionally with key/values bound to every line it writes."""
    return cast(FilteringBoundLogger, structlog.get_logger(**initial_values))


@contextmanager
def log_context(
    *,
    production_id: str | int | None = None,
    stage: str | None = None,
    attempt: int | None = None,
) -> Iterator[None]:
    """Attach production, stage and attempt to every log line written inside the block."""
    given = {"production_id": production_id, "stage": stage, "attempt": attempt}
    bound = {key: value for key, value in given.items() if value is not None}
    with structlog.contextvars.bound_contextvars(**bound):
        yield


@contextmanager
def rehearsal() -> Iterator[None]:
    """Mark every line logged inside the block `dry_run=true`, and show only its errors unless
    debugging (`-v`): a dry run's stages log like a real run's, which would read as real work."""
    with structlog.contextvars.bound_contextvars(**{REHEARSAL_KEY: True}):
        yield
