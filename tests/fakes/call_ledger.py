"""An in-memory CallLedger for pipeline unit tests: same budget rules, no database."""

from dataclasses import dataclass, field
from decimal import Decimal

from brstudio.db.models import CostSource, Production, ProviderCallStatus
from brstudio.errors import LedgerError
from brstudio.providers.budget import BudgetGuard
from brstudio.providers.call_ledger import CallEnd, OpenJob
from brstudio.providers.calls import CallSpec


@dataclass
class Row:
    """One recorded call, like a provider_calls row."""

    spec: CallSpec
    request_hash: str
    status: ProviderCallStatus
    cost_usd: Decimal
    cost_source: CostSource
    job_id: str | None = None
    error: str | None = None


@dataclass
class InMemoryCallLedger:
    """Reserve, attach and finish calls in a dict. `budgets` maps production id to its budget."""

    budgets: dict[int, Decimal] = field(default_factory=dict)
    rows: dict[int, Row] = field(default_factory=dict)

    async def spent(self, production_id: int) -> Decimal:
        return sum(
            (r.cost_usd for r in self.rows.values() if r.spec.production_id == production_id),
            Decimal(0),
        )

    async def reserve(self, spec: CallSpec, request_hash: str) -> int:
        if spec.production_id is not None:
            production = Production(
                id=spec.production_id,
                slug=f"p{spec.production_id}",
                title="test",
                target_minutes=1.0,
                budget_usd=self.budgets[spec.production_id],
            )
            await BudgetGuard(self).check(production, spec.estimate_usd)
        call_id = len(self.rows) + 1
        self.rows[call_id] = Row(
            spec,
            request_hash,
            ProviderCallStatus.SUBMITTED,
            spec.estimate_usd,
            CostSource.ESTIMATE,
        )
        return call_id

    async def attach_job(self, call_id: int, job_id: str) -> None:
        row = self.rows[call_id]
        if row.status is not ProviderCallStatus.SUBMITTED or row.job_id is not None:
            raise LedgerError(f"call {call_id} can't take a job id")
        row.job_id = job_id

    async def finish(self, call_id: int, end: CallEnd) -> None:
        row = self.rows[call_id]
        if row.status is not ProviderCallStatus.SUBMITTED:
            raise LedgerError(f"call {call_id} is not submitted")
        row.status, row.cost_usd, row.cost_source, row.error = (
            end.status,
            end.cost_usd,
            end.cost_source,
            end.error,
        )

    async def open_job(self, production_id: int | None, request_hash: str) -> OpenJob | None:
        for call_id, row in sorted(self.rows.items(), reverse=True):
            if (
                row.spec.production_id == production_id
                and row.request_hash == request_hash
                and row.status is ProviderCallStatus.SUBMITTED
                and row.job_id is not None
            ):
                return OpenJob(call_id, row.job_id)
        return None
