import asyncio

import pytest

from brstudio.config.models import Provider, load_models
from brstudio.stages.fanout import ProviderLimits, fan_out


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


async def test_fan_out_raises_a_failed_call() -> None:
    async def call(request: str) -> str:
        if request == "bad":
            raise ValueError("no")
        await asyncio.sleep(0.01)
        return request

    with pytest.raises(ExceptionGroup) as caught:
        await fan_out(["ok", "bad"], call, asyncio.Semaphore(2))

    assert caught.group_contains(ValueError, match="no")


def test_provider_limits_share_one_semaphore_per_provider() -> None:
    limits = ProviderLimits(load_models())

    image, video = limits.for_model("higgsfield_image"), limits.for_model("higgsfield_video")

    assert image is video
    assert image._value == load_models().max_concurrent(Provider.HIGGSFIELD)
    assert limits.for_model("openai_text") is not image
