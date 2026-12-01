import asyncio
from decimal import Decimal

import pytest

from brstudio.config.models import load_models
from brstudio.errors import BudgetPausedError
from brstudio.stages.fanout import ProviderSemaphores, fan_out


class Recorder:
    """A call that takes a moment, counting how many run at once and what it was asked."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.running = 0
        self.peak = 0

    async def __call__(self, request: str) -> str:
        self.calls.append(request)
        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        return request.upper()


async def test_fan_out_returns_each_requests_result() -> None:
    results = await fan_out(["a", "b"], Recorder(), asyncio.Semaphore(4))

    assert results == {"a": "A", "b": "B"}


async def test_fan_out_sends_an_equal_request_once() -> None:
    record = Recorder()

    await fan_out(["a", "b", "a"], record, asyncio.Semaphore(4))

    assert sorted(record.calls) == ["a", "b"]


@pytest.mark.parametrize("limit", [1, 2, 3])
async def test_fan_out_never_runs_more_calls_than_the_limit(limit: int) -> None:
    record = Recorder()

    await fan_out([str(n) for n in range(8)], record, asyncio.Semaphore(limit))

    assert record.peak == limit


async def test_fan_out_raises_a_typed_error_alone_so_the_cli_can_report_it() -> None:
    async def call(request: str) -> str:
        if request == "bad":
            raise BudgetPausedError(
                "spending paused at 90% of the budget",
                production_id=7,
                budget_usd=Decimal(20),
                spent_usd=Decimal(18),
                estimate_usd=Decimal("0.21"),
            )
        await asyncio.sleep(0.01)
        return request

    with pytest.raises(BudgetPausedError, match="paused at 90%"):
        await fan_out(["ok", "bad"], call, asyncio.Semaphore(2))


async def test_fan_out_raises_an_untyped_failure_as_its_group() -> None:
    async def call(request: str) -> str:
        raise ValueError("a bug")

    with pytest.raises(ExceptionGroup) as caught:
        await fan_out(["a"], call, asyncio.Semaphore(2))

    assert caught.group_contains(ValueError, match="a bug")


def _paused() -> BudgetPausedError:
    return BudgetPausedError(
        "spending paused at 90% of the budget",
        production_id=7,
        budget_usd=Decimal(20),
        spent_usd=Decimal(18),
        estimate_usd=Decimal("0.21"),
    )


async def test_fan_out_never_hides_a_bug_behind_a_typed_error() -> None:
    async def call(request: str) -> str:
        raise _paused() if request == "paused" else ValueError("a bug")

    with pytest.raises(ExceptionGroup) as caught:
        await fan_out(["paused", "bug"], call, asyncio.Semaphore(2))

    assert caught.group_contains(ValueError, match="a bug")
    assert caught.group_contains(BudgetPausedError)


async def test_fan_out_unwraps_a_typed_error_from_a_nested_group() -> None:
    async def call(request: str) -> str:
        raise ExceptionGroup("inner", [_paused()])

    with pytest.raises(BudgetPausedError, match="paused at 90%"):
        await fan_out(["a"], call, asyncio.Semaphore(1))


def test_provider_semaphores_share_one_per_provider() -> None:
    semaphores = ProviderSemaphores(load_models())

    image = semaphores.for_model("higgsfield_image")

    assert image is semaphores.for_model("higgsfield_video")  # both Higgsfield
    assert semaphores.for_model("openai_text") is not image
