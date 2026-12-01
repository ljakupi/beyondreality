import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import (
    BudgetExceededError,
    OfflineModeError,
    ProviderError,
    ProviderJobFailedError,
    ProviderPollTimeoutError,
    ProviderServerError,
    UnusableInputError,
    UnusableModelError,
)
from brstudio.hashing import sha256_file
from brstudio.providers.base import VideoRequest
from brstudio.providers.higgsfield.common import TERMS, HiggsfieldConfig
from brstudio.providers.higgsfield.video import estimate_cost
from brstudio.providers.jobs import PollPolicy
from brstudio.providers.probe import MediaInfo
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.higgsfield.harness import (
    CLIP,
    KEY_ID,
    KEY_SECRET,
    PNG_1X1,
    PRODUCTION,
    PUBLIC_URL,
    REQUEST_ID,
    UPLOAD_URL,
    VCR,
    VIDEO_BYTES,
    VIDEO_URL,
    FakeProbe,
    Harness,
    Vendor,
    accepted,
    file,
    status,
    upload_slot,
    video_done,
)

PROMPT = "A slow push-in on the observatory dome as it opens to the stars."


def _clip(harness: Harness, duration_s: float = 5.0, **extra: Any) -> VideoRequest:
    extra.setdefault("model_key", "higgsfield_video")
    extra.setdefault("prompt", PROMPT)
    extra.setdefault("keyframe", harness.keyframe)
    return VideoRequest(duration_s=duration_s, production_id=PRODUCTION, **extra)


def _flow() -> tuple[httpx.Response, ...]:
    """Upload slot, the PUT, the submit, one poll that finds it done, and the download."""
    return upload_slot(), httpx.Response(200), accepted(), video_done(), file(VIDEO_BYTES)


# --- request mapping and response parsing (cassette) ---------------------------------------


async def test_higgsfield_video_replays_the_documented_flow(harness: Harness) -> None:
    probe = FakeProbe(CLIP)

    with VCR.use_cassette("video.yaml"):
        media = await harness.video(probe=probe).generate(_clip(harness))

    assert media.path.read_bytes() == VIDEO_BYTES
    assert media.sha256 == sha256_file(media.path)
    assert (media.width, media.height, media.duration_s) == (1280, 720, 5.041667)
    assert media.licence == TERMS
    assert probe.paths == [media.path]


async def test_higgsfield_video_uploads_the_keyframe_then_submits_its_url(
    harness: Harness,
) -> None:
    vendor = Vendor(*_flow())

    await harness.video(vendor.transport()).generate(_clip(harness))

    slot, put, submit = vendor.requests[:3]
    assert slot.url == "https://api.higgsfield.ai/files/generate-upload-url"
    assert json.loads(slot.content) == {"content_type": "image/png"}
    assert (put.method, str(put.url), put.content) == ("PUT", UPLOAD_URL, PNG_1X1)
    assert put.headers["x-amz-tagging"] == "retention=temporary"
    assert submit.url == "https://api.higgsfield.ai/kling-video/v3.0/std/image-to-video"
    assert submit.headers["authorization"] == f"Key {KEY_ID}:{KEY_SECRET}"
    assert json.loads(submit.content) == {
        "prompt": PROMPT,
        "image_url": PUBLIC_URL,
        "duration": 5,
        "sound": "off",
        "cfg_scale": 0.5,
    }


async def test_higgsfield_video_never_sends_the_key_to_storage(harness: Harness) -> None:
    vendor = Vendor(*_flow())

    await harness.video(vendor.transport()).generate(_clip(harness))

    put, download = vendor.requests[1], vendor.requests[-1]
    assert "authorization" not in put.headers
    assert "authorization" not in download.headers
    assert download.url == VIDEO_URL


async def test_higgsfield_video_asks_for_whole_seconds(harness: Harness) -> None:
    vendor = Vendor(*_flow())

    await harness.video(vendor.transport()).generate(_clip(harness, 4.2))

    assert json.loads(vendor.requests[2].content)["duration"] == 5


# --- cost ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("seconds", "usd"), [(3.0, "0.3360"), (4.2, "0.5600"), (15.0, "1.6800")])
async def test_higgsfield_video_records_the_price_per_whole_second(
    harness: Harness, seconds: float, usd: str
) -> None:
    media = await harness.video(Vendor(*_flow()).transport()).generate(_clip(harness, seconds))

    row = harness.only_row()
    assert row.status is ProviderCallStatus.SUCCEEDED
    assert row.cost_usd == media.receipt.cost_usd == Decimal(usd)
    assert row.cost_source is CostSource.ESTIMATE


# --- cache and budget ----------------------------------------------------------------------


async def test_higgsfield_video_cache_hit_makes_no_http_call(harness: Harness) -> None:
    vendor = Vendor(*_flow())
    video = harness.video(vendor.transport())
    first = await video.generate(_clip(harness))

    again = await video.generate(_clip(harness))

    assert len(vendor.requests) == 5
    assert again.receipt.cached
    assert (again.path, again.duration_s) == (first.path, first.duration_s)


async def test_higgsfield_video_another_keyframe_is_a_new_request(harness: Harness) -> None:
    vendor = Vendor(*_flow(), *_flow())
    video = harness.video(vendor.transport())
    await video.generate(_clip(harness))
    other = harness.tmp_path / "other.png"
    other.write_bytes(PNG_1X1 + b"\x00")  # trailing bytes: same picture, different file

    await video.generate(_clip(harness, keyframe=other))

    assert len(vendor.requests) == 10


async def test_higgsfield_video_seed_does_not_change_the_request(harness: Harness) -> None:
    vendor = Vendor(*_flow())
    video = harness.video(vendor.transport())
    await video.generate(_clip(harness, seed=1))

    again = await video.generate(_clip(harness, seed=2))

    assert again.receipt.cached


async def test_higgsfield_video_budget_blocks_before_any_http_call(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.30")
    vendor = Vendor()

    with pytest.raises(BudgetExceededError):
        await harness.video(vendor.transport()).generate(_clip(harness, 5.0))

    assert vendor.requests == []
    assert harness.ledger.rows == {}


# --- refused before any call ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("extra", "error", "problem"),
    [
        ({"duration_s": 2.0}, UnusableInputError, "2 s is shorter than 'higgsfield_video'"),
        ({"duration_s": 15.2}, UnusableInputError, "16 s is longer than 'higgsfield_video'"),
        ({"keyframe": None}, UnusableInputError, "animates a keyframe"),
        ({"prompt": " "}, UnusableInputError, "needs a prompt"),
        ({"prompt": "x" * 2501}, UnusableInputError, "takes at most 2500"),
        ({"model_key": "video_without_a_second_price"}, UnusableModelError, "video_second"),
        ({"model_key": "higgsfield_image"}, UnusableModelError, "no price for video_second"),
        ({"model_key": "video_without_a_format"}, UnusableModelError, "request_format None"),
    ],
)
async def test_higgsfield_video_refuses_a_bad_request_before_reserving(
    harness: Harness, extra: dict[str, Any], error: type[Exception], problem: str
) -> None:
    vendor = Vendor()

    with pytest.raises(error, match=problem):
        await harness.video(vendor.transport()).generate(_clip(harness, **extra))

    assert vendor.requests == []
    assert harness.ledger.rows == {}


@pytest.mark.parametrize(
    ("content", "problem"),
    [(b"GIF89a....", "must be a PNG, JPEG or WebP"), (None, "can't read the keyframe")],
)
async def test_higgsfield_video_refuses_an_unusable_keyframe(
    harness: Harness, content: bytes | None, problem: str
) -> None:
    keyframe = harness.tmp_path / "frame.gif"
    if content is not None:
        keyframe.write_bytes(content)

    with pytest.raises(UnusableInputError, match=problem):
        await harness.video(Vendor().transport()).generate(_clip(harness, keyframe=keyframe))

    assert harness.ledger.rows == {}


def test_higgsfield_video_refuses_to_build_offline(harness: Harness) -> None:
    harness.settings = harness.settings.model_copy(update={"offline": True})

    with pytest.raises(OfflineModeError, match="HiggsfieldVideo"):
        harness.video()


# --- retries and resuming ------------------------------------------------------------------


async def test_higgsfield_video_retries_a_failed_upload(harness: Harness) -> None:
    vendor = Vendor(upload_slot(), httpx.Response(503), *_flow()[1:])

    await harness.video(vendor.transport()).generate(_clip(harness))

    assert [r.method for r in vendor.requests][:3] == ["POST", "PUT", "PUT"]


async def test_higgsfield_video_resumed_job_does_not_upload_or_submit_again(
    harness: Harness,
) -> None:
    harness.config = HiggsfieldConfig(
        registry=harness.config.registry,
        video_poll=PollPolicy(first_interval_s=5, max_interval_s=5, deadline_s=5),
    )
    vendor = Vendor(*_flow()[:3], status("in_progress"), video_done(), file(VIDEO_BYTES))
    video = harness.video(vendor.transport())

    with pytest.raises(ProviderPollTimeoutError):
        await video.generate(_clip(harness))
    media = await video.generate(_clip(harness))

    assert [r.method for r in vendor.requests] == ["POST", "PUT", "POST", "GET", "GET", "GET"]
    assert media.duration_s == CLIP.duration_s


async def test_higgsfield_video_download_failure_leaves_the_job_to_resume(
    harness: Harness,
) -> None:
    busy = [httpx.Response(503, text="unavailable") for _ in range(3)]  # every retry fails
    vendor = Vendor(*_flow()[:4], *busy, video_done(), file(VIDEO_BYTES))
    video = harness.video(vendor.transport())

    with pytest.raises(ProviderServerError, match="HTTP 503"):
        await video.generate(_clip(harness))
    await video.generate(_clip(harness))

    assert [r.method for r in vendor.requests].count("PUT") == 1
    assert harness.only_row().status is ProviderCallStatus.SUCCEEDED


# --- jobs and outputs that can't be used ---------------------------------------------------


async def test_higgsfield_video_nsfw_job_fails_at_no_cost(harness: Harness) -> None:
    vendor = Vendor(*_flow()[:3], status("nsfw"))

    with pytest.raises(ProviderJobFailedError, match=f"{REQUEST_ID} ended nsfw"):
        await harness.video(vendor.transport()).generate(_clip(harness))

    row = harness.only_row()
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.FAILED,
        Decimal(0),
        CostSource.ESTIMATE,
    )


@pytest.mark.parametrize(
    ("answers", "probe", "problem"),
    [
        ((status("completed"),), CLIP, "completed without a video"),
        ((video_done(), file(VIDEO_BYTES)), MediaInfo(1280, 720, None), "no length"),
        ((video_done(), httpx.Response(404, text="gone")), CLIP, "output is gone"),
    ],
)
async def test_higgsfield_video_unusable_completed_request_fails_at_its_estimate(
    harness: Harness, answers: tuple[httpx.Response, ...], probe: MediaInfo, problem: str
) -> None:
    vendor = Vendor(*_flow()[:3], *answers)

    with pytest.raises(ProviderJobFailedError, match=problem):
        await harness.video(vendor.transport(), FakeProbe(probe)).generate(_clip(harness))

    row = harness.only_row()
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.5600"))
    assert harness.cache_is_empty()


@pytest.mark.parametrize(
    "answers",
    [
        (
            upload_slot(),
            httpx.ConnectError("down"),
            httpx.ConnectError("down"),
            httpx.ConnectError("down"),
        ),
        (httpx.Response(200, json={"public_url": PUBLIC_URL, "upload_url": "http://x.test/u"}),),
    ],
    ids=["put-never-answers", "slot-not-https"],
)
async def test_higgsfield_video_failed_upload_costs_nothing(
    harness: Harness, answers: tuple[httpx.Response | Exception, ...]
) -> None:
    vendor = Vendor(*answers)

    with pytest.raises(ProviderError):
        await harness.video(vendor.transport()).generate(_clip(harness))

    row = harness.only_row()
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal(0))
    assert row.job_id is None


async def test_higgsfield_estimate_cost_is_the_call_video_reserves(harness: Harness) -> None:
    await harness.video(Vendor(*_flow()).transport()).generate(_clip(harness))

    assert estimate_cost(harness.config, _clip(harness)) == harness.only_row().spec
