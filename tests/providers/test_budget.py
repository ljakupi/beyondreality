from decimal import Decimal

import pytest

from brstudio.db.models import Production
from brstudio.errors import BudgetError, BudgetExceededError, BudgetPausedError
from brstudio.providers.budget import BudgetGuard

BUDGET = Decimal("20.0000")


class FixedSpent:
    """A SpentSource that reports a fixed amount for every production."""

    def __init__(self, amount: str) -> None:
        self.amount = Decimal(amount)

    async def spent(self, production_id: int) -> Decimal:
        return self.amount


def _production(budget: Decimal = BUDGET) -> Production:
    return Production(id=7, slug="rings", title="Rings", target_minutes=1.5, budget_usd=budget)


async def _check(spent: str, estimate: str, budget: Decimal = BUDGET) -> None:
    await BudgetGuard(FixedSpent(spent)).check(_production(budget), Decimal(estimate))


@pytest.mark.parametrize(
    ("spent", "estimate", "expected"),
    [
        pytest.param("17.9980", "0.0001", None, id="89.99%-spent-small-call"),
        pytest.param("17.9980", "2.0020", None, id="89.99%-spent-call-reaches-exactly-100%"),
        pytest.param("17.9980", "2.0021", BudgetExceededError, id="89.99%-spent-call-goes-over"),
        pytest.param("18.0000", "0", BudgetPausedError, id="exactly-90%-spent"),
        pytest.param("18.0000", "0.0001", BudgetPausedError, id="exactly-90%-spent-any-call"),
        pytest.param("10.0000", "10.0000", None, id="call-reaches-exactly-100%"),
        pytest.param("10.0000", "10.0001", BudgetExceededError, id="call-goes-over-by-0.0001"),
        pytest.param("20.0000", "0", BudgetPausedError, id="exactly-100%-spent"),
        pytest.param("20.0001", "0", BudgetPausedError, id="already-over-budget"),
    ],
)
async def test_budget_guard_check_at_decimal_boundaries(
    spent: str, estimate: str, expected: type[BudgetError] | None
) -> None:
    if expected is None:
        await _check(spent, estimate)
    else:
        with pytest.raises(expected):
            await _check(spent, estimate)


async def test_budget_guard_pauses_a_zero_budget() -> None:
    with pytest.raises(BudgetPausedError):
        await _check("0", "0", budget=Decimal("0"))


@pytest.mark.parametrize("estimate", ["-0.0001", "NaN", "Infinity"])
async def test_budget_guard_rejects_an_estimate_that_is_not_a_cost(estimate: str) -> None:
    with pytest.raises(ValueError, match="estimate"):
        await _check("0", estimate)


async def test_budget_guard_exceeded_error_carries_the_amounts() -> None:
    with pytest.raises(BudgetExceededError) as caught:
        await _check("10", "10.5")

    error = caught.value
    assert (error.production_id, error.budget_usd, error.spent_usd, error.estimate_usd) == (
        7,
        Decimal("20.0000"),
        Decimal("10"),
        Decimal("10.5"),
    )


async def test_budget_guard_paused_error_says_spending_is_paused() -> None:
    message = r"'rings' has spent \$18\.0000 of its \$20\.0000 budget \(90\.0%\)"
    with pytest.raises(BudgetPausedError, match=message):
        await _check("18", "0")


async def test_budget_guard_exceeded_error_names_the_production_by_slug() -> None:
    with pytest.raises(BudgetExceededError, match=r"production 'rings' to \$20\.5000"):
        await _check("10", "10.5")


async def test_budget_guard_pause_fraction_is_configurable() -> None:
    guard = BudgetGuard(FixedSpent("15"), pause_fraction=Decimal("0.75"))

    with pytest.raises(BudgetPausedError):
        await guard.check(_production(), Decimal("0"))


async def test_budget_guard_rejects_a_pause_fraction_outside_zero_to_one() -> None:
    with pytest.raises(ValueError, match="pause_fraction"):
        BudgetGuard(FixedSpent("0"), pause_fraction=Decimal("1.5"))
