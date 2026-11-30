"""The cost ledger: records each paid call in `provider_calls` and totals a production's spend."""

from dataclasses import dataclass
from decimal import ROUND_UP, Decimal

from sqlalchemy import Integer, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import CostSource, ProviderCall, ProviderCallStatus, ProviderName
from brstudio.errors import LedgerError
from brstudio.logging import get_logger

# provider_calls.cost_usd is Numeric(12, 4): amounts are kept to a hundredth of a cent.
CENT_HUNDREDTH = Decimal("0.0001")


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One provider call, as the call pipeline hands it to the ledger."""

    provider: ProviderName
    model: str
    request_hash: str
    status: ProviderCallStatus
    cost_usd: Decimal
    cost_source: CostSource
    production_id: int | None = None
    latency_ms: int | None = None
    error: str | None = None
    external_job_id: str | None = None


@dataclass(frozen=True, slots=True)
class LedgerLine:
    """What one provider model cost a production."""

    provider: ProviderName
    model: str
    calls: int
    cost_usd: Decimal


@dataclass(frozen=True, slots=True)
class LedgerSummary:
    """A production's spending: the total and a line per provider and model."""

    production_id: int
    total_usd: Decimal
    calls: int
    lines: tuple[LedgerLine, ...]


def _cost(amount: Decimal) -> Decimal:
    """A cost checked and rounded up to $0.0001, so the ledger never under-counts."""
    if not (amount.is_finite() and amount >= 0):
        raise ValueError(f"cost_usd must be a non-negative amount, got {amount}")
    return amount.quantize(CENT_HUNDREDTH, rounding=ROUND_UP)


# Milliseconds since the row was written, measured by the database at the moment of the update.
_ELAPSED_MS = func.greatest(
    0,
    func.round(func.extract("epoch", func.clock_timestamp() - ProviderCall.created_at) * 1000),
).cast(Integer)


def _amount(value: object) -> Decimal:
    """A SQL sum (or the 0 that COALESCE gives) as Decimal, quantized to 4 places."""
    return Decimal(str(value)).quantize(CENT_HUNDREDTH)


class CostLedger:
    """Reads and writes `provider_calls` in the caller's session; the caller commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, call: CallRecord) -> ProviderCall:
        """Save one call. Costs round up to $0.0001, so the ledger never under-counts.

        A `submitted` row is a reservation: it carries the estimate until `finish()` replaces it.
        """
        row = ProviderCall(
            production_id=call.production_id,
            provider=call.provider,
            model=call.model,
            request_hash=call.request_hash,
            status=call.status,
            cost_usd=_cost(call.cost_usd),
            cost_source=call.cost_source,
            latency_ms=call.latency_ms,
            error=call.error,
            external_job_id=call.external_job_id,
        )
        self._session.add(row)
        await self._session.flush()
        get_logger(production_id=call.production_id).info(
            "provider_call.recorded",
            provider=call.provider.value,
            model=call.model,
            request_hash=call.request_hash,
            status=call.status.value,
            cost_usd=str(row.cost_usd),
            cost_source=call.cost_source.value,
            latency_ms=call.latency_ms,
        )
        return row

    async def finish(
        self,
        call_id: int,
        *,
        status: ProviderCallStatus,
        cost_usd: Decimal,
        cost_source: CostSource,
        error: str | None = None,
    ) -> ProviderCall:
        """Move a `submitted` row to succeeded or failed, with its final cost.

        Latency is the time since the row was written (the reservation), as the database sees
        it, so a job resumed by a later process still gets its whole duration.
        """
        if status is ProviderCallStatus.SUBMITTED:
            raise ValueError("a call finishes as succeeded or failed, not submitted")
        row = await self._session.scalar(
            update(ProviderCall)
            .where(ProviderCall.id == call_id, ProviderCall.status == ProviderCallStatus.SUBMITTED)
            .values(
                status=status,
                cost_usd=_cost(cost_usd),
                cost_source=cost_source,
                error=error,
                latency_ms=_ELAPSED_MS,
                updated_at=func.now(),
            )
            .returning(ProviderCall)
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise LedgerError(f"provider call {call_id} is missing or not submitted")
        get_logger(production_id=row.production_id).info(
            "provider_call.finished",
            call_id=call_id,
            status=status.value,
            cost_usd=str(row.cost_usd),
            cost_source=cost_source.value,
            latency_ms=row.latency_ms,
        )
        return row

    async def attach_job_id(self, call_id: int, job_id: str) -> None:
        """Store an async job's id on its `submitted` row, so a later run can resume it."""
        attached = await self._session.scalar(
            update(ProviderCall)
            .where(
                ProviderCall.id == call_id,
                ProviderCall.status == ProviderCallStatus.SUBMITTED,
                ProviderCall.external_job_id.is_(None),
            )
            .values(external_job_id=job_id, updated_at=func.now())
            .returning(ProviderCall.id)
        )
        if attached is None:
            raise LedgerError(f"provider call {call_id} is missing, finished, or already has a job")

    async def open_job(self, production_id: int | None, request_hash: str) -> ProviderCall | None:
        """The newest `submitted` row with a job id for this request, which a rerun resumes."""
        same_production = (
            ProviderCall.production_id.is_(None)
            if production_id is None
            else ProviderCall.production_id == production_id
        )
        return await self._session.scalar(
            select(ProviderCall)
            .where(
                same_production,
                ProviderCall.request_hash == request_hash,
                ProviderCall.status == ProviderCallStatus.SUBMITTED,
                ProviderCall.external_job_id.is_not(None),
            )
            .order_by(ProviderCall.id.desc())
            .limit(1)
        )

    async def spent(self, production_id: int) -> Decimal:
        """What a production has spent: the sum of its calls' costs, to 4 decimal places.

        Includes `submitted` rows, whose cost is the estimate reserved for a call in flight.
        """
        total = await self._session.scalar(
            select(func.coalesce(func.sum(ProviderCall.cost_usd), 0)).where(
                ProviderCall.production_id == production_id
            )
        )
        return _amount(total)

    async def summary(self, production_id: int) -> LedgerSummary:
        """A production's total spend and call count, broken down by provider and model."""
        rows = await self._session.execute(
            select(
                ProviderCall.provider,
                ProviderCall.model,
                func.count(),
                func.sum(ProviderCall.cost_usd),
            )
            .where(ProviderCall.production_id == production_id)
            .group_by(ProviderCall.provider, ProviderCall.model)
            .order_by(ProviderCall.provider, ProviderCall.model)
        )
        lines = tuple(
            LedgerLine(ProviderName(provider), model, count, _amount(cost))
            for provider, model, count, cost in rows
        )
        return LedgerSummary(
            production_id=production_id,
            total_usd=_amount(sum((line.cost_usd for line in lines), Decimal(0))),
            calls=sum(line.calls for line in lines),
            lines=lines,
        )
