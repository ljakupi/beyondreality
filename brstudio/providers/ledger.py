"""The cost ledger: records each paid call in `provider_calls` and totals a production's spend."""

from dataclasses import dataclass
from decimal import ROUND_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import CostSource, ProviderCall, ProviderCallStatus, ProviderName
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


def _amount(value: object) -> Decimal:
    """A SQL sum (or the 0 that COALESCE gives) as Decimal, quantized to 4 places."""
    return Decimal(str(value)).quantize(CENT_HUNDREDTH)


class CostLedger:
    """Reads and writes `provider_calls` in the caller's session; the caller commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, call: CallRecord) -> ProviderCall:
        """Save one call. Costs round up to $0.0001, so the ledger never under-counts."""
        if not (call.cost_usd.is_finite() and call.cost_usd >= 0):
            raise ValueError(f"cost_usd must be a non-negative amount, got {call.cost_usd}")
        row = ProviderCall(
            production_id=call.production_id,
            provider=call.provider,
            model=call.model,
            request_hash=call.request_hash,
            status=call.status,
            cost_usd=call.cost_usd.quantize(CENT_HUNDREDTH, rounding=ROUND_UP),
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

    async def spent(self, production_id: int) -> Decimal:
        """What a production has spent: the sum of its calls' costs, to 4 decimal places."""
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
