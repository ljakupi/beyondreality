import random
from datetime import timedelta
from email.utils import format_datetime

import httpx
import pytest

from brstudio.config.models import Provider
from brstudio.errors import (
    ProviderRateLimitedError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderServerError,
    ProviderTimeoutError,
)
from brstudio.providers.retry import RetryingSender, RetryPolicy, parse_retry_after
from tests.fakes.clock import FakeClock

URL = "https://api.example.test/v1/thing"


class Script:
    """A MockTransport handler that answers with each response in turn and counts requests."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self._answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _sender(script: Script, clock: FakeClock, policy: RetryPolicy | None = None) -> RetryingSender:
    client = httpx.AsyncClient(transport=httpx.MockTransport(script))
    return RetryingSender(
        client,
        provider=Provider.OPENAI,
        policy=policy or RetryPolicy(),
        clock=clock,
        rng=random.Random(4),
    )


async def _send(sender: RetryingSender) -> httpx.Response:
    return await sender.send(httpx.Request("POST", URL, json={"q": 1}))


async def test_retrying_sender_returns_a_success_without_waiting() -> None:
    script, clock = Script(httpx.Response(200, json={"ok": True})), FakeClock()

    response = await _send(_sender(script, clock))

    assert (response.json(), len(script.requests), clock.sleeps) == ({"ok": True}, 1, [])


async def test_retrying_sender_waits_retry_after_seconds_on_429() -> None:
    script = Script(httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json={}))
    clock = FakeClock()

    await _send(_sender(script, clock))

    assert (clock.sleeps, len(script.requests)) == ([7.0], 2)


async def test_retrying_sender_waits_until_a_retry_after_http_date() -> None:
    clock = FakeClock()
    when = format_datetime(clock.now() + timedelta(seconds=12), usegmt=True)
    script = Script(httpx.Response(429, headers={"Retry-After": when}), httpx.Response(200))

    await _send(_sender(script, clock))

    assert clock.sleeps == [12.0]


async def test_retrying_sender_does_not_retry_a_400() -> None:
    script, clock = Script(httpx.Response(400, json={"error": "bad field"})), FakeClock()

    with pytest.raises(ProviderRequestError, match="400") as caught:
        await _send(_sender(script, clock))

    assert (len(script.requests), clock.sleeps, caught.value.status_code) == (1, [], 400)


@pytest.mark.parametrize("status", [401, 403, 404, 409, 422])
async def test_retrying_sender_never_retries_other_4xx(status: int) -> None:
    script, clock = Script(httpx.Response(status)), FakeClock()

    with pytest.raises(ProviderRequestError):
        await _send(_sender(script, clock))

    assert len(script.requests) == 1


async def test_retrying_sender_backs_off_exponentially_with_jitter_on_5xx() -> None:
    policy = RetryPolicy(max_attempts=4, base_delay_s=1.0, max_delay_s=60.0)
    script = Script(
        httpx.Response(503), httpx.Response(502), httpx.Response(500), httpx.Response(200)
    )
    clock = FakeClock()

    await _send(_sender(script, clock, policy))

    caps = [1.0, 2.0, 4.0]
    assert len(clock.sleeps) == 3
    assert all(0 <= slept <= cap for slept, cap in zip(clock.sleeps, caps, strict=True))


async def test_retrying_sender_caps_the_backoff_at_max_delay() -> None:
    policy = RetryPolicy(max_attempts=3, base_delay_s=50.0, max_delay_s=60.0)
    script = Script(httpx.Response(500), httpx.Response(500), httpx.Response(200))
    clock = FakeClock()

    await _send(_sender(script, clock, policy))

    assert max(clock.sleeps) <= 60.0


async def test_retrying_sender_raises_the_last_error_after_max_attempts() -> None:
    policy = RetryPolicy(max_attempts=3)
    script = Script(httpx.Response(503), httpx.Response(503), httpx.Response(503))

    with pytest.raises(ProviderServerError, match="503"):
        await _send(_sender(script, FakeClock(), policy))

    assert len(script.requests) == 3


async def test_retrying_sender_retries_a_timeout() -> None:
    script = Script(httpx.ReadTimeout("slow"), httpx.Response(200))

    response = await _send(_sender(script, FakeClock()))

    assert (response.status_code, len(script.requests)) == (200, 2)


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("slow"),
        httpx.ReadError("reset"),
        httpx.RemoteProtocolError("dropped mid-answer"),
        httpx.WriteTimeout("stuck sending"),
    ],
    ids=type,
)
async def test_retrying_sender_does_not_resend_an_unanswered_request_when_told_not_to(
    failure: Exception,
) -> None:
    policy = RetryPolicy(resend_unanswered=False)
    script = Script(failure, httpx.Response(200))

    with pytest.raises(ProviderTimeoutError):
        await _send(_sender(script, FakeClock(), policy))

    assert len(script.requests) == 1


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError("refused"), httpx.ConnectTimeout("slow"), httpx.PoolTimeout("busy")],
    ids=type,
)
async def test_retrying_sender_still_retries_a_request_that_never_left_when_told_not_to_resend(
    failure: Exception,
) -> None:
    policy = RetryPolicy(resend_unanswered=False)
    script = Script(failure, httpx.Response(200))

    response = await _send(_sender(script, FakeClock(), policy))

    assert (response.status_code, len(script.requests)) == (200, 2)


async def test_retrying_sender_keeps_the_start_of_a_4xx_body_on_the_error() -> None:
    script = Script(httpx.Response(401, json={"detail": {"status": "missing_permissions"}}))

    with pytest.raises(ProviderRequestError) as caught:
        await _send(_sender(script, FakeClock()))

    assert caught.value.body == '{"detail":{"status":"missing_permissions"}}'


async def test_retrying_sender_maps_a_lasting_connection_failure_to_a_timeout_error() -> None:
    policy = RetryPolicy(max_attempts=2)
    script = Script(httpx.ConnectError("refused"), httpx.ConnectError("refused"))

    with pytest.raises(ProviderTimeoutError):
        await _send(_sender(script, FakeClock(), policy))


async def test_retrying_sender_gives_up_when_retry_after_is_longer_than_allowed() -> None:
    policy = RetryPolicy(max_retry_after_s=60.0)
    script, clock = Script(httpx.Response(429, headers={"Retry-After": "3600"})), FakeClock()

    with pytest.raises(ProviderRateLimitedError) as caught:
        await _send(_sender(script, clock, policy))

    assert (caught.value.retry_after_s, clock.sleeps, len(script.requests)) == (3600.0, [], 1)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", 0.0), ("2.5", 2.5), ("-3", None), ("soon", None), ("", None)],
)
def test_parse_retry_after_reads_seconds(value: str, expected: float | None) -> None:
    assert parse_retry_after(value, FakeClock().now()) == expected


def test_parse_retry_after_treats_a_past_date_as_zero() -> None:
    clock = FakeClock()
    past = format_datetime(clock.now() - timedelta(minutes=1), usegmt=True)

    assert parse_retry_after(past, clock.now()) == 0.0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0},
        {"base_delay_s": -1.0},
        {"max_delay_s": 0.0},
        {"max_retry_after_s": -1.0},
    ],
)
def test_retry_policy_rejects_nonsense_settings(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="RetryPolicy"):
        RetryPolicy(**kwargs)  # type: ignore[arg-type]


async def test_retrying_sender_honours_retry_after_on_a_503() -> None:
    script = Script(httpx.Response(503, headers={"Retry-After": "4"}), httpx.Response(200))
    clock = FakeClock()

    await _send(_sender(script, clock))

    assert clock.sleeps == [4.0]


def test_parse_retry_after_reads_a_date_without_a_timezone_as_utc() -> None:
    clock = FakeClock()  # 2026-11-30 12:00 UTC

    assert parse_retry_after("Mon, 30 Nov 2026 12:00:09 -0000", clock.now()) == 9.0


async def test_retrying_sender_treats_a_redirect_as_an_unexpected_response() -> None:
    script = Script(httpx.Response(302, headers={"Location": "https://elsewhere.test"}))

    with pytest.raises(ProviderResponseError, match="302"):
        await _send(_sender(script, FakeClock()))

    assert len(script.requests) == 1
