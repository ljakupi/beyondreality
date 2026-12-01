from decimal import Decimal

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
