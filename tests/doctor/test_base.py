import asyncio

import pytest

from brstudio.doctor.base import CheckRegistry, CheckResult, Status, any_failed, run_checks


class StaticCheck:
    def __init__(self, name: str, status: Status = Status.OK) -> None:
        self.name = name
        self.status = status

    async def run(self) -> CheckResult:
        return CheckResult(self.name, self.status, "fine")


class CrashingCheck:
    name = "crashes"

    async def run(self) -> CheckResult:
        raise RuntimeError("boom")


class SlowCheck:
    name = "slow"

    async def run(self) -> CheckResult:
        await asyncio.sleep(10)
        return CheckResult(self.name, Status.OK, "never")


async def test_run_checks_returns_results_in_registration_order() -> None:
    registry = CheckRegistry([StaticCheck("b"), StaticCheck("a")])
    registry.add(StaticCheck("c"))

    results = await run_checks(registry)

    assert [result.name for result in results] == ["b", "a", "c"]


async def test_run_checks_turns_a_crash_into_a_failure() -> None:
    results = await run_checks(CheckRegistry([CrashingCheck(), StaticCheck("after")]))

    assert (results[0].status, results[0].detail) == (Status.FAIL, "check crashed: boom")
    assert results[1].status is Status.OK


async def test_run_checks_fails_a_check_that_times_out() -> None:
    results = await run_checks(CheckRegistry([SlowCheck()]), timeout_s=0.01)

    assert (results[0].status, results[0].detail) == (Status.FAIL, "timed out after 0.01 s")


def test_registry_rejects_a_duplicate_name() -> None:
    registry = CheckRegistry([StaticCheck("ffmpeg")])

    with pytest.raises(ValueError, match="ffmpeg"):
        registry.add(StaticCheck("ffmpeg"))


@pytest.mark.parametrize(
    ("statuses", "failed"),
    [([Status.OK, Status.WARN], False), ([Status.OK, Status.FAIL], True), ([], False)],
)
def test_any_failed_is_true_only_for_a_fail(statuses: list[Status], failed: bool) -> None:
    results = [CheckResult(str(i), status, "") for i, status in enumerate(statuses)]

    assert any_failed(results) is failed
