"""Higgsfield's free price quotes, which the live smoke tests check models.yaml against (ADR 0016).

`POST /estimate/<endpoint>` (https://docs.higgsfield.ai/docs/concepts/billing-and-retention.md,
read 2026-12-01) answers what a body would cost without starting a generation.
"""

import re
from decimal import Decimal

import httpx
import pytest

from brstudio.config.models import ModelSpec
from brstudio.config.secrets import Secret
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.higgsfield.wire import AUTH_HEADER
from brstudio.providers.retry import RetryingSender

# A per-second rate described in words, for 720p clips (the `kling_sound` format's only output)
# with sound off. Anchored on "at 720p", so a rate for another resolution can't be read by mistake.
_SOUND_OFF_RATE = re.compile(
    r"per second of output video at 720p:.*?sound=off\):\s*\$([0-9]+(?:\.[0-9]+)?)", re.DOTALL
)


async def estimate(
    sender: RetryingSender, config: HiggsfieldConfig, auth: Secret, spec: ModelSpec, body: object
) -> Decimal:
    """What Higgsfield says the request would cost (free; no generation is started)."""
    response = await sender.send(
        httpx.Request(
            "POST",
            config.url(f"/estimate/{spec.model_id}"),
            json=body,
            headers={AUTH_HEADER: auth.reveal()},
        )
    )
    answer = response.json()
    if isinstance(answer, dict) and answer.get("usd") is not None:
        return Decimal(str(answer["usd"]))
    # Some endpoints describe their rate in words instead, e.g. Kling's (seen 2026-12-01):
    # "... per second of output video at 720p: audio off (sound=off): $0.0714; audio on ...".
    # Only the 720p, sound-off body (`kling_sound`) is read this way. A body that names its own
    # resolution (`kling_resolution`, 1080p) must get a usd quote, or the check fails rather than
    # compare its price with a 720p rate.
    described = isinstance(answer, dict) and answer.get("type") == "description"
    if described and isinstance(body, dict):
        text = str(answer.get("pricing_description", ""))
        if (rate := described_rate(text, body)) is not None:
            return rate * int(str(body["duration"]))
    pytest.fail(f"/estimate/{spec.model_id} gave no usable price: {response.text[:800]}")


def described_rate(text: str, body: dict[str, object]) -> Decimal | None:
    """The per-second rate a described quote gives for `body`, or None if it gives none.

    Kling 4.0 and Seedance 2.5 (seen 2026-12-04) list a rate per resolution: "Standard
    self-serve rates in USD per video second: 720p: $0.1257; 1080p: $0.1879; …". The body's own
    `resolution` picks one; HDR costs extra, so only an SDR (or rangeless) body is read this
    way. Kling 3.0's 720p sound-off wording is read for a body without a resolution.
    """
    resolution = body.get("resolution")
    if resolution is None:
        if "sound" in body and (match := _SOUND_OFF_RATE.search(text)):
            return Decimal(match.group(1))
        return None
    if body.get("dynamic_range", "sdr") != "sdr":
        return None
    per_resolution = re.compile(rf"\b{re.escape(str(resolution))}:\s*\$([0-9]+(?:\.[0-9]+)?)")
    if match := per_resolution.search(text):
        return Decimal(match.group(1))
    return None
