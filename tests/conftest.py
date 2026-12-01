"""Suite-wide pytest hooks and fixtures: live-test budget, markers, config and Keychain fakes."""

import logging
import os
from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from pathlib import Path

import keyring
import keyring.core
import pytest
import structlog

# Private API, but pytest is pinned exactly and this is the parser `-m` itself uses.
from _pytest.mark.expression import Expression

from brstudio.config.secrets import SecretStore
from brstudio.logging import STDLIB_HANDLER_NAME
from tests.fakes.keyring import InMemoryKeyring, require_fake_keyring
from tests.live_budget import BUDGET_KEY

# Database fixtures live in a plugin so every test package (db, providers, cli) can use them;
# the live-run plugin holds the ledger every live test records its spending in.
pytest_plugins = ("tests.db_fixtures", "tests.live_ledger")

BUDGET_OPTION = "--budget-usd"


UPDATE_SNAPSHOTS_OPTION = "--update-snapshots"


def _parse_budget(raw: str) -> Decimal:
    """Parse --budget-usd as a finite dollar amount that is at least one cent once rounded."""
    try:
        budget = Decimal(raw).quantize(Decimal("0.01"))
    except InvalidOperation:  # not a number, NaN/Infinity, or too large to quantize
        raise pytest.UsageError(f"{BUDGET_OPTION} must be a dollar amount, got {raw!r}") from None
    if not budget.is_finite() or budget <= 0:  # NaN survives quantize, and NaN <= 0 raises
        raise pytest.UsageError(f"{BUDGET_OPTION} must be at least 0.01, got {raw!r}")
    return budget


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        BUDGET_OPTION,
        action="store",
        default=None,
        metavar="USD",
        help="Spending cap in USD for live (paid API) tests. Required to run any live test.",
    )
    parser.addoption(
        UPDATE_SNAPSHOTS_OPTION,
        action="store_true",
        default=False,
        help="Rewrite snapshot files (such as filtergraphs) instead of comparing with them.",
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
    # Before any test module or fixture runs, so nothing can reach the real Keychain.
    keyring.set_keyring(InMemoryKeyring())
    raw: str | None = config.getoption(BUDGET_OPTION)
    config.stash[BUDGET_KEY] = None if raw is None else _parse_budget(raw)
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
    if session.config.stash[BUDGET_KEY] is not None:
        return
    live = [item.nodeid for item in session.items if item.get_closest_marker("live")]
    if live:
        _refuse_without_budget(f"{len(live)} live test(s) selected")


@pytest.fixture
def update_snapshots(request: pytest.FixtureRequest) -> bool:
    """True when the run was asked to rewrite snapshot files rather than compare with them."""
    return bool(request.config.getoption(UPDATE_SNAPSHOTS_OPTION))


@pytest.fixture
def live_budget_usd(request: pytest.FixtureRequest) -> Decimal:
    """The --budget-usd cap, for live tests to hand to the cost ledger."""
    budget = request.config.stash[BUDGET_KEY]
    if budget is None:
        pytest.fail(f"live_budget_usd needs {BUDGET_OPTION}")
    return budget


# Loaded by name for live tests, never installed as keyring's active backend (ADR 0013).
MACOS_KEYCHAIN = "keyring.backends.macOS.Keyring"


@pytest.fixture
def live_secrets(request: pytest.FixtureRequest) -> SecretStore:
    """The real Keychain, for tests marked `live` only.

    The store reads through its own backend object, so keyring's active backend stays the
    in-memory fake and the guard below still holds for every other test.
    """
    if request.node.get_closest_marker("live") is None:
        pytest.fail("live_secrets reads the real Keychain: only tests marked live may use it")
    return SecretStore(keyring.core.load_keyring(MACOS_KEYCHAIN))


@pytest.fixture
def isolated_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """No `BR_*` variables and no `.env`: settings see only what the test sets.

    Opt-in (not autouse) because database tests need CI's BR_DATABASE_URL.
    """
    for name in [n for n in os.environ if n.upper().startswith("BR_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _reset_logging() -> Iterator[None]:
    """Undo configure_logging() after each test: structlog config, context and the root handler."""
    yield
    structlog.reset_defaults()
    structlog.contextvars.clear_contextvars()
    root = logging.getLogger()
    for handler in [h for h in root.handlers if h.get_name() == STDLIB_HANDLER_NAME]:
        root.removeHandler(handler)


@pytest.fixture(autouse=True)
def fake_keyring() -> Iterator[InMemoryKeyring]:
    """A fresh in-memory keyring for every test.

    Fails the test if a real backend is active before it (installed at import time or left behind)
    or after it (installed by the test). The fake goes back in place either way, so one leak
    doesn't fail every later test.
    """
    before = keyring.get_keyring()
    fake = InMemoryKeyring()
    keyring.set_keyring(fake)
    require_fake_keyring(before)
    yield fake
    left = keyring.get_keyring()
    keyring.set_keyring(InMemoryKeyring())
    require_fake_keyring(left)
