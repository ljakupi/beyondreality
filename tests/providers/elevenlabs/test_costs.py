import json
from decimal import Decimal

import pytest

from brstudio.config.models import ModelSpec, PriceUnit, load_models
from brstudio.errors import UnusableModelError
from brstudio.providers.elevenlabs.costs import alignment_usd, require_price, speech_usd


def _spec(prices: dict[str, str]) -> ModelSpec:
    return ModelSpec.model_validate_json(
        json.dumps(
            {
                "provider": "elevenlabs",
                "model_id": "m",
                "billing": "subscription",
                "prices": prices,
                "priced_at": "2026-11-30",
                "source": "https://elevenlabs.io/pricing/api",
            }
        )
    )


TTS = _spec({"kchar": "0.08"})
ALIGN = _spec({"audio_second": "0.0000612"})


@pytest.mark.parametrize(
    ("text", "usd"),
    [
        ("x" * 1000, "0.0800"),
        ("x" * 10_000, "0.8000"),
        ("Saturn's rings are mostly water ice.", "0.0029"),  # 36 characters: $0.00288, rounded up
    ],
)
def test_elevenlabs_speech_usd_is_the_price_per_thousand_characters(text: str, usd: str) -> None:
    assert speech_usd(TTS, text) == Decimal(usd)


@pytest.mark.parametrize(
    ("seconds", "usd"),
    [(3600.0, "0.2204"), (900.0, "0.0551"), (2.0, "0.0002")],  # $0.22032, $0.05508, $0.0001224
)
def test_elevenlabs_alignment_usd_is_the_price_per_audio_second(seconds: float, usd: str) -> None:
    assert alignment_usd(ALIGN, seconds) == Decimal(usd)


def test_elevenlabs_require_price_refuses_an_entry_without_the_unit() -> None:
    with pytest.raises(UnusableModelError, match="'narration' has no price for kchar"):
        require_price("narration", ALIGN, PriceUnit.KCHAR)


def test_elevenlabs_registry_entries_are_subscriptions_priced_in_their_units() -> None:
    registry = load_models()

    tts, align = registry.get("elevenlabs_tts"), registry.get("elevenlabs_align")

    assert (tts.billing.value, align.billing.value) == ("subscription", "subscription")
    assert PriceUnit.KCHAR in tts.prices
    assert PriceUnit.AUDIO_SECOND in align.prices
    assert tts.limits.max_chars == 10_000
