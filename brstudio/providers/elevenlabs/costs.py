"""What an ElevenLabs call costs: per thousand characters spoken, per second of audio aligned.

Read 2026-11-30:
- https://elevenlabs.io/pricing/api (text to speech, USD per 1K characters)
- https://elevenlabs.io/docs/capabilities/forced-alignment.md ("Same rate as the Speech to
  Text API", which the pricing page lists per hour of audio)

Both are covered by the monthly plan (`billing: subscription`), so these are notional costs at
the API list price. They still go into the ledger and count toward the production's budget
(ADR 0015). ElevenLabs reports no usage in its responses, so the estimate is also the cost the
ledger records (cost_source `estimate`). Text is priced per character as Python counts them,
spaces and punctuation included.
"""

from decimal import ROUND_UP, Decimal
from typing import Final

from brstudio.config.models import ModelSpec, PriceUnit
from brstudio.errors import UnusableModelError
from brstudio.providers.ledger import CENT_HUNDREDTH

THOUSAND: Final = Decimal(1000)


def require_price(key: str, spec: ModelSpec, unit: PriceUnit) -> None:
    """Refuse a registry entry with no price in the unit its calls are charged in."""
    if unit not in spec.prices:
        raise UnusableModelError(f"models.yaml {key!r} has no price for {unit.value}")


def speech_usd(spec: ModelSpec, text: str) -> Decimal:
    """The notional cost of speaking `text`."""
    return _money(spec.prices[PriceUnit.KCHAR] * len(text) / THOUSAND)


def alignment_usd(spec: ModelSpec, duration_s: float) -> Decimal:
    """The notional cost of aligning `duration_s` seconds of audio."""
    return _money(spec.prices[PriceUnit.AUDIO_SECOND] * Decimal(str(duration_s)))


def _money(amount: Decimal) -> Decimal:
    """Rounded up to the ledger's $0.0001, so a cost is never under-counted."""
    return amount.quantize(CENT_HUNDREDTH, rounding=ROUND_UP)
