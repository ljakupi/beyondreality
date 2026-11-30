"""The budget guard: no paid call starts if it would overspend, and spending pauses at 90%."""

from decimal import Decimal
from typing import Protocol

from brstudio.db.models import Production
from brstudio.errors import BudgetExceededError, BudgetPausedError
from brstudio.logging import get_logger

# The plan's "90% stop": at this share of the budget spent, the running stage pauses and escalates.
PAUSE_FRACTION = Decimal("0.90")


def check_pause_fraction(pause_fraction: Decimal) -> Decimal:
    """`pause_fraction` if it's a share of the budget in (0, 1], else ValueError."""
    if not (pause_fraction.is_finite() and 0 < pause_fraction <= 1):
        raise ValueError(f"pause_fraction must be in (0, 1], got {pause_fraction}")
    return pause_fraction


class SpentSource(Protocol):
    """Anything that knows what a production has spent so far (the cost ledger, or a fake)."""

    async def spent(self, production_id: int) -> Decimal: ...


class BudgetGuard:
    """Checks a paid call against its production's budget before the call starts."""

    def __init__(self, ledger: SpentSource, *, pause_fraction: Decimal = PAUSE_FRACTION) -> None:
        self._ledger = ledger
        self._pause_fraction = check_pause_fraction(pause_fraction)

    async def check(self, production: Production, estimate_usd: Decimal) -> None:
        """Allow the call, or raise BudgetPausedError (spent ≥ 90%) or BudgetExceededError.

        A call that brings spending to exactly the budget is allowed; $0.0001 over is not.
        """
        if not (estimate_usd.is_finite() and estimate_usd >= 0):
            raise ValueError(f"the cost estimate must be a non-negative amount, got {estimate_usd}")
        budget = production.budget_usd
        spent = await self._ledger.spent(production.id)
        amounts = {"budget_usd": budget, "spent_usd": spent, "estimate_usd": estimate_usd}
        log = get_logger(production_id=production.id, **{k: str(v) for k, v in amounts.items()})
        if spent >= budget * self._pause_fraction:
            share = f"{spent / budget:.1%}" if budget else "all"
            log.warning("budget.paused")
            raise BudgetPausedError(
                f"Production {production.slug!r} has spent ${spent:.4f} "
                f"of its ${budget:.4f} budget ({share}), so spending is paused.",
                production_id=production.id,
                **amounts,
            )
        if spent + estimate_usd > budget:
            log.warning("budget.exceeded")
            raise BudgetExceededError(
                f"A call estimated at ${estimate_usd:.4f} would take production "
                f"{production.slug!r} to ${spent + estimate_usd:.4f}, "
                f"over its ${budget:.4f} budget.",
                production_id=production.id,
                **amounts,
            )
