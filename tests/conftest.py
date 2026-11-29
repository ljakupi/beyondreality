"""Suite-wide pytest hooks: the live-test budget guard and default markers."""

from decimal import Decimal, InvalidOperation

import pytest

# Private API, but pytest is pinned exactly and this is the parser `-m` itself uses.
from _pytest.mark.expression import Expression

BUDGET_OPTION = "--budget-usd"


def _parse_budget(raw: str) -> Decimal:
    """Parse --budget-usd as a positive, finite dollar amount."""
    try:
        budget = Decimal(raw)
    except InvalidOperation:
        raise pytest.UsageError(f"{BUDGET_OPTION} must be a number, got {raw!r}") from None
    if not budget.is_finite() or budget <= 0:
        raise pytest.UsageError(f"{BUDGET_OPTION} must be a positive amount, got {raw!r}")
    return budget.quantize(Decimal("0.01"))


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        BUDGET_OPTION,
        action="store",
        default=None,
        metavar="USD",
        help="Spending cap in USD for live (paid API) tests. Required to run any live test.",
    )


def _markexpr_selects_live(markexpr: str) -> bool:
    """Whether a `-m` expression would select a test marked only `live`."""
    if not markexpr:
        return False
    return Expression.compile(markexpr).evaluate(lambda name, /, **_: name == "live")


def _refuse_without_budget(what: str) -> None:
    raise pytest.UsageError(
        f"{what} but {BUDGET_OPTION} is not set. "
        f"Live tests call paid APIs: rerun with e.g. `{BUDGET_OPTION} 2`."
    )


def pytest_configure(config: pytest.Config) -> None:
    raw: str | None = config.getoption(BUDGET_OPTION)
    config.stash[_budget_key] = None if raw is None else _parse_budget(raw)
    markexpr: str = config.getoption("markexpr")
    if raw is None and _markexpr_selects_live(markexpr):
        _refuse_without_budget(f"`-m {markexpr}` selects live tests")


@pytest.hookimpl(tryfirst=True)  # before pytest's -m filter, so `-m unit` sees the marker
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if not any(item.get_closest_marker(name) for name in ("integration", "live")):
            item.add_marker(pytest.mark.unit)


def pytest_collection_finish(session: pytest.Session) -> None:
    """Refuse to start when a live test is selected without a budget."""
    if session.config.stash[_budget_key] is not None:
        return
    live = [item.nodeid for item in session.items if item.get_closest_marker("live")]
    if live:
        _refuse_without_budget(f"{len(live)} live test(s) selected")


_budget_key = pytest.StashKey[Decimal | None]()


@pytest.fixture
def live_budget_usd(request: pytest.FixtureRequest) -> Decimal:
    """The --budget-usd cap, for live tests to hand to the cost ledger."""
    budget = request.config.stash[_budget_key]
    if budget is None:
        raise pytest.UsageError(f"live_budget_usd needs {BUDGET_OPTION}")
    return budget
