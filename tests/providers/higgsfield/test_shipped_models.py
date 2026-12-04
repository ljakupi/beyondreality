"""The shipped Higgsfield models (models.yaml) send their documented bodies and cost their price.

Bodies and prices from the model pages read 2026-12-01 (cited in models.yaml):
- the image model's API page: `prompt`, `resolution` (2k, 4k, 8k), `aspect_ratio`, nothing else;
  $0.063 a still at 2k
- the video model's API page: `image_url`, `prompt`, `duration` (3-30), `resolution` (720p,
  1080p), `dynamic_range` (sdr, hdr); $0.1879 a second at 1080p SDR
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from brstudio.config.models import load_models
from brstudio.errors import UnusableInputError
from brstudio.providers.base import ImageRequest, VideoRequest
from brstudio.providers.higgsfield import image, video
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.probe import MediaInfo
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.higgsfield.harness import (
    IMAGE_BYTES,
    PRODUCTION,
    PUBLIC_URL,
    VIDEO_BYTES,
    FakeProbe,
    Harness,
    Vendor,
    accepted,
    file,
    image_done,
    upload_slot,
    video_done,
)

STILL_PROMPT = "Saturn-like rings arc over a city at dusk, editorial photograph."
CLIP_PROMPT = "Slow push in on the rings. Camera: slow push in."
SHIPPED = load_models()
STILL_2K = MediaInfo(2560, 1440, None)  # a 2k still is larger than the 1920x1080 asked for
CLIP_1080P = MediaInfo(1920, 1080, 5.0)
END_URL = "https://cdn.example.com/input/end.png"


@pytest.fixture
def harness(tmp_path: Path, fake_keyring: InMemoryKeyring) -> Harness:
    shipped = Harness(tmp_path, fake_keyring)
    shipped.config = HiggsfieldConfig(registry=SHIPPED)
    return shipped


def _still(**extra: Any) -> ImageRequest:
    extra.setdefault("model_key", "higgsfield_image")
    extra.setdefault("width", 1920)
    extra.setdefault("height", 1080)
    return ImageRequest(prompt=STILL_PROMPT, production_id=PRODUCTION, **extra)


def _clip(harness: Harness, duration_s: float = 5.0, **extra: Any) -> VideoRequest:
    extra.setdefault("model_key", "higgsfield_video")
    return VideoRequest(
        prompt=CLIP_PROMPT,
        duration_s=duration_s,
        keyframe=harness.keyframe,
        production_id=PRODUCTION,
        **extra,
    )


def _still_flow() -> tuple[httpx.Response, ...]:
    return accepted(), image_done(), file(IMAGE_BYTES)


def _clip_flow() -> tuple[httpx.Response, ...]:
    return upload_slot(), httpx.Response(200), accepted(), video_done(), file(VIDEO_BYTES)


# --- the image model -------------------------------------------------------------------------


async def test_shipped_image_model_submits_its_documented_2k_body(harness: Harness) -> None:
    vendor = Vendor(*_still_flow())

    await harness.image(vendor.transport(), FakeProbe(STILL_2K)).generate(_still(seed=3))

    submit = vendor.requests[0]
    endpoint = SHIPPED.get("higgsfield_image").model_id
    assert submit.url == f"https://api.higgsfield.ai/{endpoint}"
    assert json.loads(submit.content) == {
        "prompt": STILL_PROMPT,
        "resolution": "2k",
        "aspect_ratio": "16:9",
    }


async def test_shipped_image_model_reports_the_larger_still_it_made(harness: Harness) -> None:
    probe = FakeProbe(STILL_2K)

    media = await harness.image(Vendor(*_still_flow()).transport(), probe).generate(_still())

    assert (media.width, media.height) == (2560, 1440)


async def test_shipped_image_model_retake_is_a_new_request(harness: Harness) -> None:
    vendor = Vendor(*_still_flow(), *_still_flow())
    images = harness.image(vendor.transport(), FakeProbe(STILL_2K))
    await images.generate(_still())

    retake = await images.generate(_still(seed=2))

    assert not retake.receipt.cached
    assert json.loads(vendor.requests[0].content) == json.loads(vendor.requests[3].content)


async def test_shipped_image_model_costs_its_list_price(harness: Harness) -> None:
    media = await harness.image(Vendor(*_still_flow()).transport(), FakeProbe(STILL_2K)).generate(
        _still()
    )

    assert harness.only_row().cost_usd == media.receipt.cost_usd == Decimal("0.0630")


async def test_shipped_image_estimate_cost_is_the_call_it_reserves(harness: Harness) -> None:
    await harness.image(Vendor(*_still_flow()).transport(), FakeProbe(STILL_2K)).generate(
        _still(seed=2)
    )

    planned = image.estimate_cost(harness.config, _still(seed=2))
    assert planned == harness.only_row().spec
    assert planned.estimate_usd == Decimal("0.0630")


async def test_shipped_image_model_refuses_a_still_larger_than_2k(harness: Harness) -> None:
    vendor = Vendor()

    with pytest.raises(UnusableInputError, match="larger than the 2k still"):
        await harness.image(vendor.transport()).generate(_still(width=3840, height=2160))

    assert vendor.requests == []
    assert harness.ledger.rows == {}


# --- the video model -------------------------------------------------------------------------


async def test_shipped_video_model_submits_its_documented_1080p_body(harness: Harness) -> None:
    vendor = Vendor(*_clip_flow())

    await harness.video(vendor.transport(), FakeProbe(CLIP_1080P)).generate(
        _clip(harness, 4.2, seed=9)
    )

    submit = vendor.requests[2]
    endpoint = SHIPPED.get("higgsfield_video").model_id
    assert submit.url == f"https://api.higgsfield.ai/{endpoint}"
    assert json.loads(submit.content) == {
        "prompt": CLIP_PROMPT,
        "image_url": PUBLIC_URL,
        "duration": 5,
        "resolution": "1080p",
        "dynamic_range": "sdr",
    }


@pytest.mark.parametrize(("seconds", "usd"), [(3.0, "0.5637"), (5.0, "0.9395"), (30.0, "5.6370")])
async def test_shipped_video_model_costs_its_list_price_per_second(
    harness: Harness, seconds: float, usd: str
) -> None:
    probe = FakeProbe(MediaInfo(1920, 1080, seconds))

    media = await harness.video(Vendor(*_clip_flow()).transport(), probe).generate(
        _clip(harness, seconds)
    )

    assert harness.only_row().cost_usd == media.receipt.cost_usd == Decimal(usd)


async def test_shipped_video_estimate_cost_is_the_call_it_reserves(harness: Harness) -> None:
    await harness.video(Vendor(*_clip_flow()).transport(), FakeProbe(CLIP_1080P)).generate(
        _clip(harness)
    )

    planned = video.estimate_cost(harness.config, _clip(harness))
    assert planned == harness.only_row().spec
    assert planned.estimate_usd == Decimal("0.9395")


async def test_shipped_video_model_takes_an_end_frame(harness: Harness) -> None:
    keyframe_upload, end_upload = _clip_flow()[:2], (upload_slot(END_URL), httpx.Response(200))
    vendor = Vendor(*keyframe_upload, *end_upload, *_clip_flow()[2:])
    end = harness.tmp_path / "end.png"
    end.write_bytes(harness.keyframe.read_bytes() + b"\x00")

    await harness.video(vendor.transport(), FakeProbe(CLIP_1080P)).generate(
        _clip(harness, end_frame=end)
    )

    assert json.loads(vendor.requests[4].content)["end_image_url"] == END_URL


# --- reference-image stills and Seedance clips (#138), beside the defaults -------------------


@pytest.mark.parametrize(
    ("key", "usd"),
    [("higgsfield_image_references", "0.0630"), ("higgsfield_image_references_seedream", "0.1080")],
)
async def test_shipped_reference_image_models_submit_their_documented_2k_body(
    harness: Harness, key: str, usd: str
) -> None:
    vendor = Vendor(upload_slot(), httpx.Response(200), *_still_flow())
    request = _still(model_key=key, references=(harness.keyframe,))

    await harness.image(vendor.transport(), FakeProbe(STILL_2K)).generate(request)

    submit = vendor.requests[2]
    assert submit.url == f"https://api.higgsfield.ai/{SHIPPED.get(key).model_id}"
    assert json.loads(submit.content) == {
        "prompt": STILL_PROMPT,
        "image_urls": [PUBLIC_URL],
        "resolution": "2k",
        "aspect_ratio": "16:9",
    }
    assert harness.only_row().cost_usd == Decimal(usd)
    assert image.estimate_cost(harness.config, request) == harness.only_row().spec


@pytest.mark.parametrize(
    "key", ["higgsfield_image_references", "higgsfield_image_references_seedream"]
)
def test_shipped_reference_image_models_take_at_most_ten_references(key: str) -> None:
    assert SHIPPED.get(key).limits.max_images == 10


async def test_shipped_seedance_model_submits_its_documented_1080p_body(harness: Harness) -> None:
    vendor = Vendor(*_clip_flow())
    request = _clip(harness, 4.0, model_key="higgsfield_video_seedance")

    await harness.video(vendor.transport(), FakeProbe(CLIP_1080P)).generate(request)

    submit = vendor.requests[2]
    endpoint = SHIPPED.get("higgsfield_video_seedance").model_id
    assert submit.url == f"https://api.higgsfield.ai/{endpoint}"
    assert json.loads(submit.content) == {
        "prompt": CLIP_PROMPT,
        "image_url": PUBLIC_URL,
        "duration": 4,
        "resolution": "1080p",
        "bitrate_mode": "high",
        "generate_audio": False,
    }
    assert harness.only_row().cost_usd == Decimal("2.6072")
    assert video.estimate_cost(harness.config, request) == harness.only_row().spec


@pytest.mark.parametrize(("seconds", "problem"), [(3.0, "shorter"), (30.5, "longer")])
async def test_shipped_seedance_model_refuses_a_length_outside_4_to_30_s(
    harness: Harness, seconds: float, problem: str
) -> None:
    vendor = Vendor()

    with pytest.raises(UnusableInputError, match=problem):
        await harness.video(vendor.transport()).generate(
            _clip(harness, seconds, model_key="higgsfield_video_seedance")
        )

    assert vendor.requests == []


@pytest.mark.parametrize(("seconds", "problem"), [(2.0, "shorter"), (30.5, "longer")])
async def test_shipped_video_model_refuses_a_length_outside_3_to_30_s(
    harness: Harness, seconds: float, problem: str
) -> None:
    vendor = Vendor()

    with pytest.raises(UnusableInputError, match=problem):
        await harness.video(vendor.transport()).generate(_clip(harness, seconds))

    assert vendor.requests == []
