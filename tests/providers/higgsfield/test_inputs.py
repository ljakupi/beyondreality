"""Reference images and end frames (#138): uploaded inside submit, hashed by role and SHA-256."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from brstudio.errors import BudgetExceededError, UnusableInputError
from brstudio.providers.base import ImageRequest, VideoRequest
from brstudio.providers.calls import CallSpec
from brstudio.providers.higgsfield import image, video
from brstudio.providers.higgsfield.inputs import with_urls
from brstudio.providers.probe import MediaInfo
from brstudio.providers.request_hash import request_hash
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.higgsfield.harness import (
    END_FRAME_ENDPOINT,
    IMAGE_BYTES,
    PNG_1X1,
    PRODUCTION,
    REFERENCE_ENDPOINT,
    SEEDANCE_ENDPOINT,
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

PROMPT = "The observatory from @image_1, painted in the style of @image_2."
CLIP_PROMPT = "The dome opens and the telescope swings towards the rings."
CLIP_1080P = MediaInfo(1920, 1080, 5.0)
FIRST_URL = "https://cdn.example.com/input/first.png"
SECOND_URL = "https://cdn.example.com/input/second.png"


def _png(harness: Harness, name: str, tail: bytes = b"") -> Path:
    """A distinct PNG file: trailing bytes make another file of the same picture."""
    path = harness.tmp_path / name
    path.write_bytes(PNG_1X1 + tail)
    return path


def _still(references: tuple[Path, ...], **extra: Any) -> ImageRequest:
    extra.setdefault("model_key", "reference_image")
    return ImageRequest(
        prompt=PROMPT,
        width=1920,
        height=1080,
        production_id=PRODUCTION,
        references=references,
        **extra,
    )


def _clip(harness: Harness, end_frame: Path | None, **extra: Any) -> VideoRequest:
    extra.setdefault("model_key", "kling_resolution_video")
    return VideoRequest(
        prompt=CLIP_PROMPT,
        duration_s=5.0,
        keyframe=harness.keyframe,
        production_id=PRODUCTION,
        end_frame=end_frame,
        **extra,
    )


def _uploads(*urls: str) -> tuple[httpx.Response, ...]:
    """An upload slot and its PUT for each URL, in order."""
    return tuple(answer for url in urls for answer in (upload_slot(url), httpx.Response(200)))


def _still_flow(*urls: str) -> tuple[httpx.Response, ...]:
    return *_uploads(*urls), accepted(), image_done(), file(IMAGE_BYTES)


def _clip_flow(*urls: str) -> tuple[httpx.Response, ...]:
    return *_uploads(*urls), accepted(), video_done(), file(VIDEO_BYTES)


def _hash(call: CallSpec) -> str:
    """The request hash the pipeline keys the call's cache entry and ledger row by."""
    return request_hash(
        provider=call.provider, model=call.model, params=call.params, inputs=call.inputs
    )


def _submitted(vendor: Vendor) -> dict[str, Any]:
    [submit] = [r for r in vendor.requests if r.url.path.startswith("/example/")]
    body: dict[str, Any] = json.loads(submit.content)
    return body


# --- reference images ---------------------------------------------------------------------


async def test_reference_image_uploads_each_reference_and_submits_their_urls_in_order(
    harness: Harness,
) -> None:
    vendor = Vendor(*_still_flow(FIRST_URL, SECOND_URL))
    style, subject = _png(harness, "style.png"), _png(harness, "subject.png", b"\x00")

    await harness.image(vendor.transport()).generate(_still((subject, style)))

    puts = [r.content for r in vendor.requests if r.method == "PUT"]
    assert puts == [PNG_1X1 + b"\x00", PNG_1X1]
    assert vendor.requests[4].url == f"https://api.higgsfield.ai/{REFERENCE_ENDPOINT}"
    assert _submitted(vendor) == {
        "prompt": PROMPT,
        "image_urls": [FIRST_URL, SECOND_URL],
        "resolution": "2k",
        "aspect_ratio": "16:9",
    }


async def test_reference_image_uploads_a_repeated_reference_once(harness: Harness) -> None:
    vendor = Vendor(*_still_flow(FIRST_URL))
    style = _png(harness, "style.png")
    copy = _png(harness, "copy.png")  # the same bytes under another name

    await harness.image(vendor.transport()).generate(_still((style, copy)))

    assert [r.method for r in vendor.requests].count("PUT") == 1
    assert _submitted(vendor)["image_urls"] == [FIRST_URL, FIRST_URL]


async def test_reference_image_same_files_are_a_cache_hit(harness: Harness) -> None:
    vendor = Vendor(*_still_flow(FIRST_URL))
    images = harness.image(vendor.transport())
    await images.generate(_still((_png(harness, "style.png"),)))

    again = await images.generate(_still((_png(harness, "renamed.png"),)))

    assert again.receipt.cached
    assert len(vendor.requests) == 5


@pytest.mark.parametrize(
    "other",
    [
        lambda h: (_png(h, "edited.png", b"\x01"),),  # the reference's bytes changed
        lambda h: (_png(h, "style.png"), _png(h, "subject.png", b"\x00")),  # one more
    ],
    ids=["changed-file", "added-file"],
)
def test_reference_image_changed_references_are_a_new_request(harness: Harness, other: Any) -> None:
    first = image.estimate_cost(harness.config, _still((_png(harness, "style.png"),)))

    second = image.estimate_cost(harness.config, _still(other(harness)))

    assert _hash(first) != _hash(second)


def test_reference_image_same_bytes_under_another_name_hash_the_same(harness: Harness) -> None:
    first = image.estimate_cost(harness.config, _still((_png(harness, "style.png"),)))

    second = image.estimate_cost(harness.config, _still((_png(harness, "copy.png"),)))

    assert _hash(first) == _hash(second)


def test_reference_image_hashes_each_reference_by_role(harness: Harness) -> None:
    style, subject = _png(harness, "style.png"), _png(harness, "subject.png", b"\x00")

    planned = image.estimate_cost(harness.config, _still((subject, style)))
    swapped = image.estimate_cost(harness.config, _still((style, subject)))

    assert set(planned.inputs) == {"reference_1", "reference_2"}
    assert _hash(planned) != _hash(swapped)  # order is meaning: @image_1 is the first


async def test_reference_image_estimate_cost_is_the_call_it_reserves(harness: Harness) -> None:
    style = _png(harness, "style.png")
    await harness.image(Vendor(*_still_flow(FIRST_URL)).transport()).generate(_still((style,)))

    assert image.estimate_cost(harness.config, _still((style,))) == harness.only_row().spec


@pytest.mark.parametrize(
    ("model_key", "count", "problem"),
    [
        ("higgsfield_image", 1, "takes no reference images"),
        ("reference_image", 0, "needs at least one reference image"),
        ("reference_image", 4, "4 reference images; 'reference_image' takes at most 3"),
    ],
)
async def test_reference_image_refuses_references_the_model_cannot_take_before_reserving(
    harness: Harness, model_key: str, count: int, problem: str
) -> None:
    vendor = Vendor()
    references = tuple(_png(harness, f"r{n}.png", bytes([n])) for n in range(count))

    with pytest.raises(UnusableInputError, match=problem):
        await harness.image(vendor.transport()).generate(_still(references, model_key=model_key))

    assert vendor.requests == []
    assert harness.ledger.rows == {}


async def test_reference_image_refuses_an_unreadable_reference(harness: Harness) -> None:
    with pytest.raises(UnusableInputError, match="can't read the reference image 1"):
        await harness.image(Vendor().transport()).generate(
            _still((harness.tmp_path / "missing.png",))
        )

    assert harness.ledger.rows == {}


# --- end frames -------------------------------------------------------------------------------


async def test_end_frame_is_uploaded_after_the_keyframe_and_submitted_as_its_url(
    harness: Harness,
) -> None:
    vendor = Vendor(*_clip_flow(FIRST_URL, SECOND_URL))
    end = _png(harness, "end.png", b"\x02")

    await harness.video(vendor.transport(), FakeProbe(CLIP_1080P)).generate(_clip(harness, end))

    puts = [r.content for r in vendor.requests if r.method == "PUT"]
    assert puts == [PNG_1X1, PNG_1X1 + b"\x02"]
    assert vendor.requests[4].url == f"https://api.higgsfield.ai/{END_FRAME_ENDPOINT}"
    assert _submitted(vendor) == {
        "prompt": CLIP_PROMPT,
        "image_url": FIRST_URL,
        "end_image_url": SECOND_URL,
        "duration": 5,
        "resolution": "1080p",
        "dynamic_range": "sdr",
    }


async def test_seedance_clip_submits_its_documented_body(harness: Harness) -> None:
    vendor = Vendor(*_clip_flow(FIRST_URL, SECOND_URL))
    end = _png(harness, "end.png", b"\x02")

    await harness.video(vendor.transport(), FakeProbe(CLIP_1080P)).generate(
        _clip(harness, end, model_key="seedance_video")
    )

    assert vendor.requests[4].url == f"https://api.higgsfield.ai/{SEEDANCE_ENDPOINT}"
    assert _submitted(vendor) == {
        "prompt": CLIP_PROMPT,
        "image_url": FIRST_URL,
        "end_image_url": SECOND_URL,
        "duration": 5,
        "resolution": "1080p",
        "bitrate_mode": "high",
        "generate_audio": False,
    }


async def test_end_frame_same_as_the_keyframe_is_uploaded_once(harness: Harness) -> None:
    vendor = Vendor(*_clip_flow(FIRST_URL))

    await harness.video(vendor.transport(), FakeProbe(CLIP_1080P)).generate(
        _clip(harness, harness.keyframe)
    )

    assert [r.method for r in vendor.requests].count("PUT") == 1
    body = _submitted(vendor)
    assert body["image_url"] == body["end_image_url"] == FIRST_URL


def test_end_frame_changes_the_request_hash(harness: Harness) -> None:
    without = video.estimate_cost(harness.config, _clip(harness, None))
    first = video.estimate_cost(harness.config, _clip(harness, _png(harness, "a.png", b"\x01")))
    second = video.estimate_cost(harness.config, _clip(harness, _png(harness, "b.png", b"\x02")))
    same = video.estimate_cost(harness.config, _clip(harness, _png(harness, "c.png", b"\x02")))

    assert len({_hash(without), _hash(first), _hash(second)}) == 3
    assert _hash(second) == _hash(same)


async def test_end_frame_estimate_cost_is_the_call_it_reserves(harness: Harness) -> None:
    end = _png(harness, "end.png", b"\x02")
    await harness.video(
        Vendor(*_clip_flow(FIRST_URL, SECOND_URL)).transport(), FakeProbe(CLIP_1080P)
    ).generate(_clip(harness, end))

    assert video.estimate_cost(harness.config, _clip(harness, end)) == harness.only_row().spec


async def test_end_frame_refused_on_a_model_without_one_before_reserving(
    harness: Harness,
) -> None:
    vendor = Vendor()

    with pytest.raises(UnusableInputError, match="takes no end frame"):
        await harness.video(vendor.transport()).generate(
            _clip(harness, _png(harness, "end.png"), model_key="higgsfield_video")
        )

    assert vendor.requests == []
    assert harness.ledger.rows == {}


async def test_end_frame_refused_when_unreadable(harness: Harness) -> None:
    with pytest.raises(UnusableInputError, match="can't read the end frame"):
        await harness.video(Vendor().transport()).generate(
            _clip(harness, harness.tmp_path / "missing.png")
        )

    assert harness.ledger.rows == {}


# --- nothing is uploaded before the budget is reserved ----------------------------------------


async def test_reference_image_over_budget_uploads_nothing(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.01")
    vendor = Vendor()

    with pytest.raises(BudgetExceededError):
        await harness.image(vendor.transport()).generate(_still((_png(harness, "style.png"),)))

    assert vendor.requests == []


async def test_end_frame_clip_over_budget_uploads_nothing(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.01")
    vendor = Vendor()

    with pytest.raises(BudgetExceededError):
        await harness.video(vendor.transport()).generate(
            _clip(harness, _png(harness, "end.png", b"\x02"))
        )

    assert vendor.requests == []


# --- swapping placeholders for upload URLs ----------------------------------------------------


def test_with_urls_leaves_a_prompt_that_reads_like_a_placeholder_alone() -> None:
    body = {"prompt": "input:keyframe", "image_url": "input:keyframe"}

    assert with_urls(body, {"keyframe": FIRST_URL}) == {
        "prompt": "input:keyframe",
        "image_url": FIRST_URL,
    }


def test_with_urls_refuses_a_placeholder_without_an_upload() -> None:
    with pytest.raises(UnusableInputError, match="names the end frame but carries none"):
        with_urls({"end_image_url": "input:end_frame"}, {"keyframe": FIRST_URL})
