from decimal import Decimal

import pytest

from brstudio.errors import (
    BrStudioError,
    ProviderError,
    ProviderJobFailedError,
    ProviderPollTimeoutError,
    ProviderRateLimitedError,
    ProviderRequestError,
    ProviderResponseError,
    ProviderServerError,
    ProviderTimeoutError,
)


class _SampleError(BrStudioError):
    pass


def test_brstudio_error_catches_subclasses() -> None:
    with pytest.raises(BrStudioError, match="boom"):
        raise _SampleError("boom")


@pytest.mark.parametrize(
    ("error", "retryable", "rejected"),
    [
        pytest.param(ProviderRequestError("bad", provider="openai", status_code=400), False, True),
        pytest.param(ProviderRateLimitedError("slow", provider="openai"), True, True),
        pytest.param(ProviderServerError("down", provider="openai", status_code=503), True, True),
        pytest.param(ProviderTimeoutError("no answer", provider="openai"), True, False),
        pytest.param(
            ProviderPollTimeoutError("late", provider="higgsfield", job_id="j1"), False, False
        ),
        pytest.param(
            ProviderJobFailedError("failed", provider="higgsfield", job_id="j1"), False, False
        ),
        pytest.param(ProviderResponseError("garbled", provider="openai"), False, False),
    ],
)
def test_provider_error_says_whether_to_retry_and_whether_it_was_rejected(
    error: ProviderError, retryable: bool, rejected: bool
) -> None:
    assert isinstance(error, BrStudioError)
    assert (error.retryable, error.rejected) == (retryable, rejected)


def test_provider_rate_limited_error_carries_retry_after() -> None:
    error = ProviderRateLimitedError("slow", provider="openai", retry_after_s=7.5)

    assert (error.status_code, error.retry_after_s, error.provider) == (429, 7.5, "openai")


def test_provider_job_failed_error_carries_the_reported_cost() -> None:
    error = ProviderJobFailedError(
        "failed", provider="higgsfield", job_id="j1", cost_usd=Decimal("0.25")
    )

    assert (error.job_id, error.cost_usd) == ("j1", Decimal("0.25"))
