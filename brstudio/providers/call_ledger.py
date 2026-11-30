"""The call ledger the pipeline writes to: reserve, attach a job id, finish. Each step commits.

A reservation is a `submitted` provider_calls row carrying the call's estimate, written while
the production's row is locked (ADR 0010). The lock makes check-then-reserve atomic between
concurrent calls; the row keeps the estimate counted in the budget after the lock is released,
for as long as the call runs. `finish()` then replaces the estimate with the final cost.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.db.models import CostSource, ProviderCallStatus, ProviderName
from brstudio.db.productions import lock_production
from brstudio.errors import LedgerError
from brstudio.providers.budget import PAUSE_FRACTION, BudgetGuard, check_pause_fraction
from brstudio.providers.calls import CallSpec
from brstudio.providers.ledger import CallRecord, CostLedger


@dataclass(frozen=True, slots=True)
class OpenJob:
    """An async job that was submitted and never finished: a rerun polls it again."""

    call_id: int
    job_id: str


@dataclass(frozen=True, slots=True)
class CallEnd:
    """How a call ended and what it cost."""

    status: ProviderCallStatus
    cost_usd: Decimal
    cost_source: CostSource
    error: str | None = None


class CallLedger(Protocol):
    """Where the pipeline records each call. Every method's write is durable when it returns."""

    async def reserve(self, spec: CallSpec, request_hash: str) -> int:
        """Check the budget and reserve the estimate; return the new call's id.

        Raises BudgetPausedError or BudgetExceededError, writing nothing.
        """
        ...

    async def attach_job(self, call_id: int, job_id: str) -> None:
        """Store an async job's id on its call, before the first poll."""
        ...

    async def finish(self, call_id: int, end: CallEnd) -> None:
        """Replace the reservation with the call's outcome and final cost."""
        ...

    async def open_job(self, production_id: int | None, request_hash: str) -> OpenJob | None:
        """A submitted, unfinished job for this request, if there is one."""
        ...


class PostgresCallLedger:
    """The CallLedger on `provider_calls`, one short committed transaction per step."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        pause_fraction: Decimal = PAUSE_FRACTION,
    ) -> None:
        self._sessions = sessions
        self._pause_fraction = check_pause_fraction(pause_fraction)

    async def reserve(self, spec: CallSpec, request_hash: str) -> int:
        """Lock the production, check its budget, and commit a `submitted` row with the estimate."""
        async with self._sessions.begin() as session:
            ledger = CostLedger(session)
            if spec.production_id is not None:
                production = await lock_production(session, spec.production_id)
                if production is None:
                    raise LedgerError(f"production {spec.production_id} doesn't exist")
                guard = BudgetGuard(ledger, pause_fraction=self._pause_fraction)
                await guard.check(production, spec.estimate_usd)
            row = await ledger.record(
                CallRecord(
                    production_id=spec.production_id,
                    provider=ProviderName(spec.provider.value),
                    model=spec.model,
                    request_hash=request_hash,
                    status=ProviderCallStatus.SUBMITTED,
                    cost_usd=spec.estimate_usd,
                    cost_source=CostSource.ESTIMATE,
                )
            )
            return row.id

    async def attach_job(self, call_id: int, job_id: str) -> None:
        """Commit the job id on the call's row."""
        async with self._sessions.begin() as session:
            await CostLedger(session).attach_job_id(call_id, job_id)

    async def finish(self, call_id: int, end: CallEnd) -> None:
        """Commit the call's outcome."""
        async with self._sessions.begin() as session:
            await CostLedger(session).finish(
                call_id,
                status=end.status,
                cost_usd=end.cost_usd,
                cost_source=end.cost_source,
                error=end.error,
            )

    async def open_job(self, production_id: int | None, request_hash: str) -> OpenJob | None:
        """The newest resumable job for this request."""
        async with self._sessions() as session:
            row = await CostLedger(session).open_job(production_id, request_hash)
        if row is None or row.external_job_id is None:
            return None
        return OpenJob(call_id=row.id, job_id=row.external_job_id)
