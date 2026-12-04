"""The reference-image and end-frame live smoke test (#138), capped at $0.70.

It asks Higgsfield's free `/estimate` first: the reference-image stills (Kling Image 4.0 edit at
1280x720 and 1920x1080, Seedream 5.0 Pro edit at 1920x1080), Seedance 2.5's shortest and longest
1080p clips, and the shipped Kling 4.0 clip with an end frame. If any `models.yaml` price is
lower, it fails listing them, having spent nothing (ADR 0016). Seedance's first real clip comes in
the style test (#140); a 4 s one at 1080p costs $2.61.

Then it pays for one 1280x720 still guided by a 640x360 reference image ($0.063) and a 3 s Kling
4.0 clip from that still to the reference image, also 16:9, as its end frame ($0.56): $0.63,
above the usual $0.50 for the same reason as `test_live.py` (ADR 0027). Run it only on request:

    uv run pytest -m live --budget-usd 0.7 tests/providers/higgsfield/test_live_references.py

It needs what `test_live.py` needs: the key in the Keychain, a funded balance, FFmpeg on PATH and
Postgres. It records into `tests/cassettes/higgsfield/live/` (the quotes in one cassette, the
still and clip in another, which `test_recorded.py` replays).
"""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.higgsfield.bodies import (
    image_format,
    image_request,
    video_body,
    video_format,
)
from brstudio.providers.higgsfield.client import HiggsfieldClient
from brstudio.providers.higgsfield.common import HiggsfieldConfig, authorization
from brstudio.providers.higgsfield.costs import image_usd, video_usd
from brstudio.providers.higgsfield.image import HiggsfieldImage
from brstudio.providers.higgsfield.inputs import load_input, with_urls
from brstudio.providers.higgsfield.video import HiggsfieldVideo
from brstudio.providers.higgsfield.wire import reference_role
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.probe import FFprobe
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.cassettes import recording_vcr
from tests.providers.higgsfield import smoke
from tests.providers.higgsfield.quotes import estimate

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.70")
RECORD = recording_vcr("higgsfield", serializer="yaml")
STILLS = (
    ("higgsfield_image_references", smoke.WIDTH, smoke.HEIGHT),
    ("higgsfield_image_references", 1920, 1080),
    ("higgsfield_image_references_seedream", 1920, 1080),
)
CLIPS = (
    ("higgsfield_video_seedance", 4),
    ("higgsfield_video_seedance", 30),
    ("higgsfield_video", 3),
)


async def _low_prices(
    sender: RetryingSender, config: HiggsfieldConfig, client: HiggsfieldClient, secrets: SecretStore
) -> list[str]:
    """Every quote above its models.yaml price, all free."""
    auth = authorization(secrets.require(SecretName.HIGGSFIELD))
    reference = load_input(smoke.REFERENCE_IMAGE, reference_role(1))
    url = await client.upload(auth, reference.data, reference.content_type)
    low: list[str] = []
    for key, width, height in STILLS:
        spec = config.registry.get(key)
        body, _ = image_request(
            image_format(key, spec),
            endpoint=spec.model_id,
            prompt=smoke.REFERENCE_PROMPT,
            width=width,
            height=height,
            seed=None,
            references=1,
        )
        quote = await estimate(sender, config, auth, spec, with_urls(body, {reference.role: url}))
        if image_usd(spec) < quote:
            low.append(f"{key} {width}x{height}: Higgsfield quotes ${quote}")
    for key, seconds in CLIPS:
        spec = config.registry.get(key)
        body = video_body(
            video_format(key, spec),
            prompt=smoke.END_FRAME_PROMPT,
            image_url=url,
            duration_s=seconds,
            end_image_url=url,
        )
        quote = await estimate(sender, config, auth, spec, body)
        if video_usd(spec, seconds) < quote:
            low.append(f"{key} {seconds} s: Higgsfield quotes ${quote} (${quote / seconds:.4f}/s)")
    return low


async def test_live_higgsfield_follows_a_reference_and_ends_on_an_end_frame(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    before = await live_ledger.spent()
    clock = SystemClock()
    cache = ResponseCache(tmp_path / "_cache")
    pipeline = CallPipeline(cache=cache, ledger=live_ledger.ledger, clock=clock)
    config = HiggsfieldConfig(registry=load_models())
    settings = Settings(offline=False, _env_file=None)

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as http:
        sender = RetryingSender(http, provider=Provider.HIGGSFIELD, clock=clock)
        client = HiggsfieldClient(sender=sender, config=config, cache=cache, probe=FFprobe())
        images = HiggsfieldImage(
            settings=settings,
            secrets=live_secrets,
            pipeline=pipeline,
            sender=sender,
            cache=cache,
            config=config,
        )
        videos = HiggsfieldVideo(
            settings=settings,
            secrets=live_secrets,
            pipeline=pipeline,
            sender=sender,
            cache=cache,
            config=config,
        )

        with RECORD.use_cassette(smoke.REFERENCE_QUOTES_CASSETTE):
            low = await _low_prices(sender, config, client, live_secrets)
        assert not low, "models.yaml prices below Higgsfield's /estimate:\n" + "\n".join(low)

        with RECORD.use_cassette(smoke.REFERENCE_CASSETTE):
            still, clip = await smoke.reference_still_and_end_frame_clip(
                images, videos, live_ledger.production_id
            )

    smoke.check(still, clip)
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
