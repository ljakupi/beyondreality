"""The live smoke's reading of Higgsfield's described quotes (its words, seen 2026-12-04)."""

from decimal import Decimal

import pytest

from tests.providers.higgsfield.quotes import described_rate

KLING_4 = (
    "Standard self-serve rates in USD per video second: 720p: $0.1257; 1080p: $0.1879; "
    "4K: $0.549. Total price = selected rate \u00d7 output duration in seconds.\n\n"
    "HDR adds $0.047 per second of output video at 1080p or $0.078 at 4K, after base-price "
    "discounts, including "
    "fixed-price agreements. SDR has no additional charge."
)
SEEDANCE_2_5 = (
    "Standard self-serve rates in USD per video second: 480p: $0.1177; 720p: $0.2647; "
    "1080p: $0.6518. Total price = selected rate \u00d7 output duration in seconds."
)
KLING_3 = (
    "Price per second of output video at 720p: audio off (sound=off): $0.0714; audio on "
    "(sound=on): $0.1071."
)


@pytest.mark.parametrize(
    ("text", "body", "rate"),
    [
        (KLING_4, {"resolution": "1080p", "dynamic_range": "sdr"}, "0.1879"),
        (KLING_4, {"resolution": "720p", "dynamic_range": "sdr"}, "0.1257"),
        (SEEDANCE_2_5, {"resolution": "1080p", "bitrate_mode": "high"}, "0.6518"),
        (KLING_3, {"sound": "off"}, "0.0714"),
    ],
)
def test_described_rate_reads_the_bodys_own_resolution(
    text: str, body: dict[str, object], rate: str
) -> None:
    assert described_rate(text, body) == Decimal(rate)


@pytest.mark.parametrize(
    ("text", "body"),
    [
        (KLING_4, {"resolution": "1080p", "dynamic_range": "hdr"}),  # HDR costs extra
        (SEEDANCE_2_5, {"resolution": "4k"}),  # not listed
        (KLING_4, {"sound": "off"}),  # no 720p sound-off wording
        (KLING_3, {"sound": "on"}),  # sound on costs more than the sound-off rate
        (f"HDR: 1080p: $0.047. {KLING_4}", {"resolution": "1080p"}),  # two rates: ambiguous
    ],
)
def test_described_rate_gives_none_rather_than_a_wrong_rate(
    text: str, body: dict[str, object]
) -> None:
    assert described_rate(text, body) is None
