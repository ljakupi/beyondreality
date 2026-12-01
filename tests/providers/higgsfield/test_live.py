"""The Higgsfield live smoke test, capped at $0.50: one 720p still, then a 3 s clip from it.

At the registry's prices that is $0.006 + 3 x $0.0714 = $0.22. Before any paid call it asks
Higgsfield's free `/estimate` endpoint (https://docs.higgsfield.ai/docs/concepts/
billing-and-retention.md, read 2026-12-01) what a 720p and a 1080p still and a 3 s and a 15 s clip
cost (the clip quotes use an uploaded placeholder keyframe). If any `models.yaml` price is lower,
it fails listing every quote that is higher (ADR 0016), having spent nothing. Run it only on
request:

    uv run pytest -m live --budget-usd 0.5 tests/providers/higgsfield/test_live.py

It needs the key in the Keychain as `<key id>:<key secret>` (`uv run br secrets set
higgsfield`), a funded balance, FFmpeg on PATH (FFprobe reads the outputs) and Postgres. Its
calls are recorded in the run's smoke production (`tests/live_ledger.py`), capped at
--budget-usd for the whole run, and into `tests/cassettes/higgsfield/live/`: the quotes in one
cassette, the still and the clip in another, which the replay test uses.
"""

import re
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.config.models import ModelSpec, Provider, load_models
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.base import ImageRequest, VideoRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.fakes.media import MediaMaker
from brstudio.providers.higgsfield.client import HiggsfieldClient
from brstudio.providers.higgsfield.common import HiggsfieldConfig, authorization
from brstudio.providers.higgsfield.costs import image_usd, video_usd
from brstudio.providers.higgsfield.image import HiggsfieldImage
from brstudio.providers.higgsfield.video import HiggsfieldVideo, load_keyframe
from brstudio.providers.higgsfield.wire import AUTH_HEADER, image_body, video_body
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.probe import FFprobe
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.cassettes import recording_vcr
from tests.providers.higgsfield.smoke import (
    CLIP_SECONDS,
    GENERATE_CASSETTE,
    HEIGHT,
    IMAGE_PROMPT,
    QUOTES_CASSETTE,
    VIDEO_PROMPT,
    WIDTH,
)

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
RECORD = recording_vcr("higgsfield", serializer="yaml")
QUOTED_SIZES = ((WIDTH, HEIGHT), (1920, 1080))  # 720p and 1080p
QUOTED_SECONDS = (CLIP_SECONDS, 15)
# A per-second rate described in words, for 720p clips (Kling standard's only output) with sound
# off. Anchored on "at 720p", so a rate for another resolution can't be read by mistake.
_SOUND_OFF_RATE = re.compile(
    r"per second of output video at 720p:.*?sound=off\):\s*\$([0-9]+(?:\.[0-9]+)?)", re.DOTALL
)


async def _estimate(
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
    if isinstance(answer, dict) and answer.get("type") == "description" and isinstance(body, dict):
        text = str(answer.get("pricing_description", ""))
        if match := _SOUND_OFF_RATE.search(text):
            return Decimal(match.group(1)) * int(body["duration"])
    pytest.fail(f"/estimate/{spec.model_id} gave no usable price: {response.text[:800]}")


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
            keyframe = load_keyframe(placeholder.path)
            uploader = HiggsfieldClient(sender=sender, config=config, cache=cache, probe=FFprobe())
            url = await uploader.upload(auth, keyframe.data, keyframe.content_type)
            low: list[str] = []
            for width, height in QUOTED_SIZES:
                body = image_body(prompt=IMAGE_PROMPT, width=width, height=height, seed=None)
                quote = await _estimate(sender, config, auth, image_spec, body)
                if image_usd(image_spec) < quote:
                    low.append(f"higgsfield_image {width}x{height}: Higgsfield quotes ${quote}")
            for seconds in QUOTED_SECONDS:
                body = video_body(prompt=VIDEO_PROMPT, image_url=url, duration_s=seconds)
                quote = await _estimate(sender, config, auth, video_spec, body)
                if video_usd(video_spec, seconds) < quote:
                    low.append(
                        f"higgsfield_video {seconds} s: Higgsfield quotes ${quote} "
                        f"(${quote / seconds:.4f} a second)"
                    )
            assert not low, "models.yaml prices below Higgsfield's /estimate:\n" + "\n".join(low)

        with RECORD.use_cassette(GENERATE_CASSETTE):
            still = await images.generate(
                ImageRequest("higgsfield_image", IMAGE_PROMPT, WIDTH, HEIGHT, None, production)
            )
            clip = await videos.generate(
                VideoRequest(
                    "higgsfield_video", VIDEO_PROMPT, CLIP_SECONDS, still.path, None, production
                )
            )

    assert still.width is not None
    assert still.height is not None
    assert still.width > still.height
    assert clip.duration_s is not None
    assert clip.duration_s >= CLIP_SECONDS - 0.5
    assert clip.licence is not None
    assert clip.licence.commercial_ok
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
