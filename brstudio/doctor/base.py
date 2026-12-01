"""The doctor's check registry and runner. Imports nothing else from brstudio, so any layer
(providers in M2, for auth checks) can add checks without an import cycle."""

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import structlog

DEFAULT_TIMEOUT_S = 10.0


class Status(StrEnum):
    """A check's outcome. Only FAIL makes `br doctor` exit 1. SKIP: not checked, and why."""

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class CheckResult:
    """One line of the doctor's report, with a hint saying how to fix anything not OK."""

    name: str
    status: Status
    detail: str
    hint: str | None = None


class Check(Protocol):
    """Something `br doctor` checks. `run()` reports problems as a result instead of raising."""

    @property
    def name(self) -> str: ...

    async def run(self) -> CheckResult: ...


@dataclass(frozen=True, slots=True)
class FixedCheck:
    """A check whose result is known before it runs, such as a row skipped for a stated reason."""

    result: CheckResult

    @property
    def name(self) -> str:
        return self.result.name

    async def run(self) -> CheckResult:
        return self.result


class CheckRegistry:
    """The checks `br doctor` runs, in the order they were added. Names are unique."""

    def __init__(self, checks: Iterable[Check] = ()) -> None:
        self._checks: list[Check] = []
        for check in checks:
            self.add(check)

    def add(self, check: Check) -> None:
        """Append a check; a second check with the same name is a programming error."""
        if any(existing.name == check.name for existing in self._checks):
            raise ValueError(f"a doctor check named {check.name!r} is already registered")
        self._checks.append(check)

    @property
    def checks(self) -> tuple[Check, ...]:
        """The registered checks, in order."""
        return tuple(self._checks)


async def _run_one(check: Check, timeout_s: float) -> CheckResult:
    try:
        return await asyncio.wait_for(check.run(), timeout_s)
    except TimeoutError:
        return CheckResult(check.name, Status.FAIL, f"timed out after {timeout_s:g} s")
    except Exception as error:
        # Not swallowed: logged with its traceback and reported as a FAIL row, so one broken
        # check can't hide the rest of the report.
        structlog.get_logger().exception("doctor.check_crashed", check=check.name)
        return CheckResult(check.name, Status.FAIL, f"check crashed: {error}")


async def run_checks(
    registry: CheckRegistry, *, timeout_s: float = DEFAULT_TIMEOUT_S
) -> list[CheckResult]:
    """Run every check in order. A check that crashes or times out becomes a FAIL row.

    The timeout can only interrupt a check while it awaits (database, subprocess, network);
    a blocking synchronous call inside `run()` runs to completion.
    """
    return [await _run_one(check, timeout_s) for check in registry.checks]


def any_failed(results: Sequence[CheckResult]) -> bool:
    """Whether any check failed (warnings don't count)."""
    return any(result.status is Status.FAIL for result in results)
