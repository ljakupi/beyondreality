from decimal import Decimal
from pathlib import Path

import pytest

from brstudio.db.models import ProviderName
from brstudio.providers.ledger import LedgerLine, LedgerSummary
from tests.live_ledger import summary_lines


def test_summary_lines_total_each_model_and_name_the_command() -> None:
    summary = LedgerSummary(
        production_id=7,
        total_usd=Decimal("0.3412"),
        calls=3,
        lines=(
            LedgerLine(ProviderName.OPENAI, "gpt-a", 2, Decimal("0.0412")),
            LedgerLine(ProviderName.HIGGSFIELD, "soul", 1, Decimal("0.3")),
        ),
    )

    lines = summary_lines("smoke-live-1", Decimal("2"), summary)

    assert lines == [
        "smoke-live-1: $0.3412 of $2.00, 3 calls",
        "  openai gpt-a: 2 calls, $0.0412",
        "  higgsfield soul: 1 call, $0.3000",
        "See it any time with: uv run br cost smoke-live-1",
    ]


# --- The live-only guard, in an isolated pytest run ---------------------------------

CONFTEST = Path(__file__).with_name("conftest.py")
NOT_LIVE_ASKS_FOR_THE_LEDGER = """
async def test_not_live(live_ledger):
    pass
"""


def test_live_ledger_refuses_a_test_not_marked_live_before_touching_the_database(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Unreachable: if the guard ran after creating the smoke production, this would say so.
    monkeypatch.setenv("BR_DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/nowhere")
    pytester.makeconftest(CONFTEST.read_text())
    pytester.makeini(
        "[pytest]\nasyncio_mode = auto\nasyncio_default_fixture_loop_scope = function\n"
        "markers =\n    unit\n    integration\n    live\n"
    )
    pytester.makepyfile(test_suite=NOT_LIVE_ASKS_FOR_THE_LEDGER)

    result = pytester.runpytest("--budget-usd", "0.01")

    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*only tests marked live may use it*"])
    result.stdout.no_fnmatch_line("*record their spending in the ledger*")
