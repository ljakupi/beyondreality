"""The Higgsfield live smoke test, capped at $0.70: one 1280x720 still, then a 3 s clip from it.

At the registry's prices that is $0.063 + 3 x $0.1879 = $0.63: the shipped clip model's shortest
1080p clip alone is $0.56, so this test can't stay under the usual $0.50 (ADR 0027). Before any
paid call it asks Higgsfield's free `/estimate` endpoint (https://docs.higgsfield.ai/docs/concepts/
billing-and-retention.md, read 2026-12-01) what a 1280x720 and a 1920x1080 still and the shortest
and longest clip cost (the clip quotes use an uploaded placeholder keyframe). If any `models.yaml`
price is lower, it fails listing every quote that is higher (ADR 0016), having spent nothing. Run
it only on request:

    uv run pytest -m live --budget-usd 0.7 tests/providers/higgsfield/test_live.py

It needs the key in the Keychain as `<key id>:<key secret>` (`uv run br secrets set
higgsfield`), a funded balance, FFmpeg on PATH (FFprobe reads the outputs) and Postgres. Its
calls are recorded in the run's smoke production (`tests/live_ledger.py`), capped at
--budget-usd for the whole run, and into `tests/cassettes/higgsfield/live/`: the quotes in one
cassette, the still and the clip in another, which `test_recorded.py` replays.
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
from brstudio.providers.fakes.media import MediaMaker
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
from brstudio.providers.higgsfield.inputs import load_input
from brstudio.providers.higgsfield.video import HiggsfieldVideo
from brstudio.providers.higgsfield.wire import KEYFRAME_ROLE
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.probe import FFprobe
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.cassettes import recording_vcr
from tests.providers.higgsfield import smoke
from tests.providers.higgsfield.quotes import estimate
from tests.providers.higgsfield.smoke import (
    GENERATE_CASSETTE,
    HEIGHT,
    IMAGE_PROMPT,
    QUOTES_CASSETTE,
    VIDEO_PROMPT,
    WIDTH,
)

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.70")
RECORD = recording_vcr("higgsfield", serializer="yaml")
QUOTED_SIZES = ((WIDTH, HEIGHT), (1920, 1080))  # the smoke size and the production keyframe


async def test_live_higgsfield_makes_a_still_and_animates_it(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    before = await live_ledger.spent()
    production = live_ledger.production_id
    clock = SystemClock()
    cache = ResponseCache(tmp_path / "_cache")
    pipeline = CallPipeline(cache=cache, ledger=live_ledger.ledger, clock=clock)
    registry = load_models()
    config = HiggsfieldConfig(registry=registry)
    settings = Settings(offline=False, _env_file=None)
    auth = authorization(live_secrets.require(SecretName.HIGGSFIELD))
    image_spec = registry.get("higgsfield_image")
    video_spec = registry.get("higgsfield_video")
    still_format = image_format("higgsfield_image", image_spec)
    clip_format = video_format("higgsfield_video", video_spec)
    longest = int(video_spec.limits.max_clip_s or smoke.CLIP_SECONDS)

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        sender = RetryingSender(client, provider=Provider.HIGGSFIELD, clock=clock)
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

        # Every quote first, all free, so one run reports every price that is too low.
        with RECORD.use_cassette(QUOTES_CASSETTE):
            placeholder = await MediaMaker(cache).still(WIDTH, HEIGHT, "0x203040")
            keyframe = load_input(placeholder.path, KEYFRAME_ROLE)
            uploader = HiggsfieldClient(sender=sender, config=config, cache=cache, probe=FFprobe())
            url = await uploader.upload(auth, keyframe.data, keyframe.content_type)
            low: list[str] = []
            for width, height in QUOTED_SIZES:
                body, _ = image_request(
                    still_format,
                    endpoint=image_spec.model_id,
                    prompt=IMAGE_PROMPT,
                    width=width,
                    height=height,
                    seed=None,
                )
                quote = await estimate(sender, config, auth, image_spec, body)
                if image_usd(image_spec) < quote:
                    low.append(f"higgsfield_image {width}x{height}: Higgsfield quotes ${quote}")
            for seconds in (smoke.CLIP_SECONDS, longest):
                body = video_body(
                    clip_format, prompt=VIDEO_PROMPT, image_url=url, duration_s=seconds
                )
                quote = await estimate(sender, config, auth, video_spec, body)
                if video_usd(video_spec, seconds) < quote:
                    low.append(
                        f"higgsfield_video {seconds} s: Higgsfield quotes ${quote} "
                        f"(${quote / seconds:.4f} a second)"
                    )
            assert not low, "models.yaml prices below Higgsfield's /estimate:\n" + "\n".join(low)

        with RECORD.use_cassette(GENERATE_CASSETTE):
            still, clip = await smoke.still_and_clip(images, videos, production)

    smoke.check(still, clip)
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
