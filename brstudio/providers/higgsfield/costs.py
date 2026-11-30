"""What a Higgsfield call costs: a price per image for stills, per second for clips.

Higgsfield bills in USD from a prepaid balance and charges only requests that complete
(https://docs.higgsfield.ai/docs/concepts/billing-and-retention.md, read 2026-12-01). Its
responses report no cost, so the estimate from `models.yaml` is also what the ledger records
(cost_source `estimate`). The registry prices started from Higgsfield's published starting rates
(https://higgsfield.ai/blog/higgsfield-api) and were corrected from its `/estimate` quotes on
2026-12-01. Rates "vary with resolution and audio", so the live smoke test checks them against
`/estimate` again (ADR 0016).
"""

from decimal import ROUND_UP, Decimal

from brstudio.config.models import ModelSpec, PriceUnit
from brstudio.errors import UnusableModelError
from brstudio.providers.ledger import CENT_HUNDREDTH


def require_price(key: str, spec: ModelSpec, unit: PriceUnit) -> None:
    """Refuse a registry entry with no price in the unit its calls are charged in."""
    if unit not in spec.prices:
        raise UnusableModelError(f"models.yaml {key!r} has no price for {unit.value}")


def image_usd(spec: ModelSpec) -> Decimal:
    """The cost of one still."""
    return _money(spec.prices[PriceUnit.IMAGE])


def video_usd(spec: ModelSpec, seconds: int) -> Decimal:
    """The cost of a clip `seconds` long."""
    return _money(spec.prices[PriceUnit.VIDEO_SECOND] * seconds)


def _money(amount: Decimal) -> Decimal:
    """Rounded up to the ledger's $0.0001, so a cost is never under-counted."""
    return amount.quantize(CENT_HUNDREDTH, rounding=ROUND_UP)
