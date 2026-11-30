"""The call pipeline: the one path every paid provider call takes (red lines 3 and 5).

    request hash → cache lookup → budget check and reservation → call (with retries)
    → ledger row finished → cache write → typed result

The cache comes first, so a hit is free even once a production is paused. The reservation
commits before the call starts, and an async job's id commits before its first poll, so a
killed or failed run can be resumed without paying twice. Adapters do the HTTP (through a
RetryingSender); the pipeline decides what is recorded and what it costs.
"""

from collections.abc import Awaitable, Callable
from decimal import Decimal

from structlog.typing import FilteringBoundLogger

from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import ProviderError, ProviderJobFailedError
from brstudio.logging import get_logger
from brstudio.providers.cache import ResponseCache
from brstudio.providers.call_ledger import CallEnd, CallLedger
from brstudio.providers.calls import CallOutcome, CallReceipt, CallResult, CallSpec
from brstudio.providers.clock import Clock
from brstudio.providers.jobs import AsyncJob, PollPolicy, poll_until_done
from brstudio.providers.request_hash import request_hash

# provider_calls.error is TEXT, but a whole HTML error page helps nobody.
ERROR_CHARS = 1000


class CallPipeline:
    """Runs provider calls through the cache, the budget and the ledger."""

    def __init__(
        self,
        *,
        cache: ResponseCache,
        ledger: CallLedger,
        clock: Clock,
        poll_policy: PollPolicy | None = None,
    ) -> None:
        self._cache = cache
        self._ledger = ledger
        self._clock = clock
        self._poll_policy = poll_policy or PollPolicy()

    async def run(self, spec: CallSpec, call: Callable[[], Awaitable[CallOutcome]]) -> CallResult:
        """Make one request-response call, or serve it from the cache."""
        key = _hash(spec)
        if (hit := self._cached(spec, key)) is not None:
            return hit
        call_id = await self._ledger.reserve(spec, key)
        outcome = await self._or_fail(spec, key, call_id, call)
        return await self._succeed(spec, key, call_id, outcome)

    async def run_job(
        self, spec: CallSpec, job: AsyncJob, *, poll_policy: PollPolicy | None = None
    ) -> CallResult:
        """Submit an async job and poll it to the end, or resume the one already submitted.

        Once the provider has accepted the job, only the job's own failure closes its row.
        Any other error while polling (the deadline, a failing status endpoint, no answer)
        leaves the call `submitted` with its job id and reserved estimate, because the job
        may still run and be charged; running the same call again resumes it.
        """
        key = _hash(spec)
        if (hit := self._cached(spec, key)) is not None:
            return hit
        log = _log(spec, key)
        if (open_job := await self._ledger.open_job(spec.production_id, key)) is not None:
            call_id, job_id = open_job.call_id, open_job.job_id
            log.info("provider.job_resumed", call_id=call_id, job_id=job_id)
        else:
            call_id = await self._ledger.reserve(spec, key)
            job_id = await self._or_fail(spec, key, call_id, job.submit)
            await self._ledger.attach_job(call_id, job_id)
            log.info("provider.job_submitted", call_id=call_id, job_id=job_id)
        policy = poll_policy or self._poll_policy
        try:
            outcome = await poll_until_done(
                job, job_id, provider=spec.provider, policy=policy, clock=self._clock
            )
        except ProviderJobFailedError as error:
            await self._fail(spec, key, call_id, error)
            raise
        except Exception as error:
            log.warning(
                "provider.job_left_open",
                call_id=call_id,
                job_id=job_id,
                error=f"{type(error).__name__}: {error}"[:ERROR_CHARS],
            )
            raise
        return await self._succeed(spec, key, call_id, outcome)

    def _cached(self, spec: CallSpec, key: str) -> CallResult | None:
        response = self._cache.get_json(key)
        if response is None:
            return None
        _log(spec, key).info("provider.cache_hit")
        return CallResult(response, CallReceipt(key, True, Decimal(0), None, None))

    async def _or_fail[T](
        self, spec: CallSpec, key: str, call_id: int, step: Callable[[], Awaitable[T]]
    ) -> T:
        """Run `step`; if it raises, record the call as failed and re-raise."""
        try:
            return await step()
        except Exception as error:
            await self._fail(spec, key, call_id, error)
            raise

    async def _fail(self, spec: CallSpec, key: str, call_id: int, error: Exception) -> None:
        end = _failure(spec, error)
        await self._ledger.finish(call_id, end)
        _log(spec, key).warning(
            "provider.call_failed", call_id=call_id, error=end.error, cost_usd=str(end.cost_usd)
        )

    async def _succeed(
        self, spec: CallSpec, key: str, call_id: int, outcome: CallOutcome
    ) -> CallResult:
        """Finish the ledger row with the final cost, then cache the response."""
        if outcome.cost_usd is None:
            cost, source = spec.estimate_usd, CostSource.ESTIMATE
        else:
            cost, source = outcome.cost_usd, CostSource.REPORTED
        await self._ledger.finish(call_id, CallEnd(ProviderCallStatus.SUCCEEDED, cost, source))
        self._cache.put_json(key, outcome.response)
        _log(spec, key).info(
            "provider.call_done", call_id=call_id, cost_usd=str(cost), cost_source=source.value
        )
        return CallResult(outcome.response, CallReceipt(key, False, cost, source, call_id))


def _hash(spec: CallSpec) -> str:
    return request_hash(
        provider=spec.provider, model=spec.model, params=spec.params, inputs=spec.inputs
    )


def _failure(spec: CallSpec, error: Exception) -> CallEnd:
    """What a failed call costs: what the provider reported, else $0 if it refused the
    request, else the estimate, because it may have done (and charged for) the work."""
    message = f"{type(error).__name__}: {error}"[:ERROR_CHARS]
    if isinstance(error, ProviderError) and error.cost_usd is not None:
        return CallEnd(ProviderCallStatus.FAILED, error.cost_usd, CostSource.REPORTED, message)
    if isinstance(error, ProviderError) and error.rejected:
        return CallEnd(ProviderCallStatus.FAILED, Decimal(0), CostSource.ESTIMATE, message)
    return CallEnd(ProviderCallStatus.FAILED, spec.estimate_usd, CostSource.ESTIMATE, message)


def _log(spec: CallSpec, key: str | None) -> FilteringBoundLogger:
    return get_logger(production_id=spec.production_id).bind(
        provider=spec.provider.value, model=spec.model, request_hash=key
    )
