import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import (
    BudgetExceededError,
    MalformedSecretError,
    MediaToolMissingError,
    MissingSecretError,
    OfflineModeError,
    ProviderJobFailedError,
    ProviderPollTimeoutError,
    ProviderRequestError,
    ProviderResponseError,
    UnusableInputError,
    UnusableModelError,
)
from brstudio.providers.base import ImageRequest
from brstudio.providers.higgsfield.common import TERMS, HiggsfieldConfig
from brstudio.providers.higgsfield.image import estimate_cost
from brstudio.providers.jobs import PollPolicy
from brstudio.providers.probe import MediaInfo
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.higgsfield.harness import (
    IMAGE_BYTES,
    IMAGE_URL,
    KEY_ID,
    KEY_SECRET,
    PRODUCTION,
    REQUEST_ID,
    STILL,
    VCR,
    FakeProbe,
    Harness,
    MissingProbe,
    UnreadableProbe,
    Vendor,
    accepted,
    file,
    image_done,
    status,
)

PROMPT = "A lone observatory on a ridge under the Milky Way, editorial photograph."


def _image(**extra: Any) -> ImageRequest:
    extra.setdefault("model_key", "higgsfield_image")
    extra.setdefault("prompt", PROMPT)
    extra.setdefault("width", 1920)
    extra.setdefault("height", 1080)
    return ImageRequest(production_id=PRODUCTION, **extra)


def _done() -> tuple[httpx.Response, ...]:
    """A submit, one poll that finds it done, and the download."""
    return accepted(), image_done(), file(IMAGE_BYTES)


# --- request mapping and response parsing (cassette) ---------------------------------------


async def test_higgsfield_image_replays_the_documented_flow(harness: Harness) -> None:
    probe = FakeProbe(STILL)

    with VCR.use_cassette("image.yaml"):
        media = await harness.image(probe=probe).generate(_image())

    assert media.path.read_bytes() == IMAGE_BYTES
    assert media.path.is_relative_to(harness.cache.root / "blobs")
    assert (media.width, media.height, media.duration_s) == (1920, 1080, None)
    assert probe.paths == [media.path]


async def test_higgsfield_image_carries_the_terms_of_use(harness: Harness) -> None:
    media = await harness.image(Vendor(*_done()).transport()).generate(_image())

    assert media.licence == TERMS
    assert media.licence.terms_url == "https://higgsfield.ai/terms-of-use-agreement"
    assert media.licence.commercial_ok


async def test_higgsfield_image_submits_the_soul_body_with_the_key(harness: Harness) -> None:
    vendor = Vendor(*_done())

    await harness.image(vendor.transport()).generate(_image(seed=42))

    submit = vendor.requests[0]
    assert submit.url == "https://api.higgsfield.ai/higgsfield-ai/soul/v2/standard"
    assert submit.headers["authorization"] == f"Key {KEY_ID}:{KEY_SECRET}"
    assert json.loads(submit.content) == {
        "prompt": PROMPT,
        "aspect_ratio": "16:9",
        "resolution": "1080p",
        "enhance_prompt": False,
        "style_id": "3db34ab5-3439-4317-9e03-08dc30852e69",
        "batch_size": 1,
        "seed": 42,
    }


async def test_higgsfield_image_polls_the_request_then_downloads_it(harness: Harness) -> None:
    vendor = Vendor(accepted(), status("queued"), status("in_progress"), *_done()[1:])

    await harness.image(vendor.transport()).generate(_image())

    assert vendor.urls()[1:] == [
        f"GET https://api.higgsfield.ai/requests/{REQUEST_ID}/status",
        f"GET https://api.higgsfield.ai/requests/{REQUEST_ID}/status",
        f"GET https://api.higgsfield.ai/requests/{REQUEST_ID}/status",
        f"GET {IMAGE_URL}",
    ]
    assert harness.clock.sleeps == [2.0, 3.0, 4.5]


async def test_higgsfield_image_never_sends_the_key_to_the_download_host(
    harness: Harness,
) -> None:
    vendor = Vendor(*_done())

    await harness.image(vendor.transport()).generate(_image())

    download = vendor.requests[-1]
    assert "authorization" not in download.headers


async def test_higgsfield_image_sends_a_uuid_idempotency_key(harness: Harness) -> None:
    vendor = Vendor(*_done())

    await harness.image(vendor.transport()).generate(_image())

    uuid.UUID(vendor.requests[0].headers["idempotency-key"])


async def test_higgsfield_image_reports_the_size_it_got_not_the_size_asked(
    harness: Harness,
) -> None:
    probe = FakeProbe(MediaInfo(1344, 768, None))

    media = await harness.image(Vendor(*_done()).transport(), probe).generate(_image())

    assert (media.width, media.height) == (1344, 768)


# --- cost ------------------------------------------------------------------------------------


async def test_higgsfield_image_records_the_price_per_image(harness: Harness) -> None:
    media = await harness.image(Vendor(*_done()).transport()).generate(_image())

    row = harness.only_row()
    assert row.status is ProviderCallStatus.SUCCEEDED
    assert row.cost_usd == media.receipt.cost_usd == Decimal("0.0032")
    assert row.cost_source is CostSource.ESTIMATE
    assert row.job_id == REQUEST_ID


# --- cache and budget ----------------------------------------------------------------------


async def test_higgsfield_image_cache_hit_makes_no_http_call(harness: Harness) -> None:
    vendor = Vendor(*_done())
    image = harness.image(vendor.transport())
    first = await image.generate(_image())

    again = await image.generate(_image())

    assert len(vendor.requests) == 3
    assert again.receipt.cached
    assert (again.path, again.sha256, again.width) == (first.path, first.sha256, first.width)


async def test_higgsfield_image_another_seed_is_a_new_request(harness: Harness) -> None:
    vendor = Vendor(*_done(), *_done())
    image = harness.image(vendor.transport())
    await image.generate(_image(seed=1))

    await image.generate(_image(seed=2))

    assert len(vendor.requests) == 6


async def test_higgsfield_image_budget_blocks_before_any_http_call(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.001")
    vendor = Vendor()

    with pytest.raises(BudgetExceededError):
        await harness.image(vendor.transport()).generate(_image())

    assert vendor.requests == []
    assert harness.ledger.rows == {}


# --- refused before any call ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_", "error", "problem"),
    [
        (_image(width=1000, height=700), UnusableInputError, "isn't an aspect ratio Soul makes"),
        (_image(width=3840, height=2160), UnusableInputError, "larger than Soul makes"),
        (_image(seed=0), UnusableInputError, "seed 0 is outside"),
        (_image(seed=1_000_001), UnusableInputError, "outside 1-1000000"),
        (_image(prompt="   "), UnusableInputError, "needs a prompt"),
        (_image(model_key="higgsfield_video"), UnusableModelError, "no price for image"),
        (_image(model_key="openai_text"), UnusableModelError, "is a openai model"),
        (_image(model_key="image_without_a_format"), UnusableModelError, "request_format None"),
    ],
)
async def test_higgsfield_image_refuses_a_bad_request_before_reserving(
    harness: Harness, request_: ImageRequest, error: type[Exception], problem: str
) -> None:
    vendor = Vendor()

    with pytest.raises(error, match=problem):
        await harness.image(vendor.transport()).generate(request_)

    assert vendor.requests == []
    assert harness.ledger.rows == {}


async def test_higgsfield_image_without_a_key_reserves_nothing(harness: Harness) -> None:
    harness.secrets = SecretStore(InMemoryKeyring())

    with pytest.raises(MissingSecretError):
        await harness.image(Vendor().transport()).generate(_image())

    assert harness.ledger.rows == {}


@pytest.mark.parametrize("stored", ["only-an-id", ":secret", "id:"])
async def test_higgsfield_image_refuses_a_key_without_id_and_secret(
    harness: Harness, stored: str
) -> None:
    harness.secrets.store(SecretName.HIGGSFIELD, Secret(stored))

    with pytest.raises(MalformedSecretError, match="<key id>:<key secret>") as caught:
        await harness.image(Vendor().transport()).generate(_image())

    assert stored not in str(caught.value)
    assert harness.ledger.rows == {}


def test_higgsfield_image_refuses_to_build_offline(harness: Harness) -> None:
    harness.settings = harness.settings.model_copy(update={"offline": True})

    with pytest.raises(OfflineModeError, match="HiggsfieldImage"):
        harness.image()


# --- retries -------------------------------------------------------------------------------


async def test_higgsfield_image_retries_a_full_queue_with_the_same_idempotency_key(
    harness: Harness,
) -> None:
    full = httpx.Response(
        429,
        headers={"Retry-After": "30"},
        json={"detail": {"code": "account_queue_full", "retryable": True}},
    )
    vendor = Vendor(full, *_done())

    await harness.image(vendor.transport()).generate(_image())

    first, second = vendor.requests[:2]
    assert harness.clock.sleeps[0] == 30.0
    assert first.headers["idempotency-key"] == second.headers["idempotency-key"]


async def test_higgsfield_image_retries_a_server_error_while_polling(harness: Harness) -> None:
    vendor = Vendor(accepted(), httpx.Response(502, text="bad gateway"), *_done()[1:])

    await harness.image(vendor.transport()).generate(_image())

    assert len(vendor.requests) == 4
    assert harness.only_row().status is ProviderCallStatus.SUCCEEDED


@pytest.mark.parametrize("code", [400, 403, 422])
async def test_higgsfield_image_does_not_retry_a_refused_request(
    harness: Harness, code: int
) -> None:
    vendor = Vendor(httpx.Response(code, json={"detail": "Not enough credits"}))

    with pytest.raises(ProviderRequestError, match=f"HTTP {code}"):
        await harness.image(vendor.transport()).generate(_image())

    assert len(vendor.requests) == 1
    assert harness.only_row().cost_usd == 0


# --- jobs that end badly -------------------------------------------------------------------


@pytest.mark.parametrize("state", ["failed", "nsfw", "canceled"])
async def test_higgsfield_image_job_without_output_fails_at_no_cost(
    harness: Harness, state: str
) -> None:
    vendor = Vendor(accepted(), status(state, error="content policy"))

    with pytest.raises(ProviderJobFailedError, match=f"ended {state}: content policy"):
        await harness.image(vendor.transport()).generate(_image())

    row = harness.only_row()
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.FAILED,
        Decimal(0),
        CostSource.ESTIMATE,  # Higgsfield reports no cost; its billing docs say $0
    )
    assert harness.cache_is_empty()


async def test_higgsfield_image_rerun_after_a_failed_job_submits_with_a_new_key(
    harness: Harness,
) -> None:
    vendor = Vendor(accepted(), status("nsfw"), *_done())
    image = harness.image(vendor.transport())
    with pytest.raises(ProviderJobFailedError):
        await image.generate(_image())

    await image.generate(_image())

    first, second = (r for r in vendor.requests if r.method == "POST")
    assert first.headers["idempotency-key"] != second.headers["idempotency-key"]


async def test_higgsfield_image_poll_timeout_leaves_the_job_to_resume(harness: Harness) -> None:
    harness.config = HiggsfieldConfig(
        registry=harness.config.registry,
        image_poll=PollPolicy(first_interval_s=1, max_interval_s=1, deadline_s=2),
    )
    vendor = Vendor(accepted(), status("queued"), status("queued"), *_done()[1:])
    image = harness.image(vendor.transport())

    with pytest.raises(ProviderPollTimeoutError):
        await image.generate(_image())
    media = await image.generate(_image())

    assert [r.method for r in vendor.requests].count("POST") == 1
    assert media.path.read_bytes() == IMAGE_BYTES
    assert harness.only_row().status is ProviderCallStatus.SUCCEEDED


async def test_higgsfield_image_unknown_status_leaves_the_job_open(harness: Harness) -> None:
    vendor = Vendor(accepted(), status("paused"))

    with pytest.raises(ProviderResponseError, match="status 'paused'"):
        await harness.image(vendor.transport()).generate(_image())

    row = harness.only_row()
    assert (row.status, row.job_id) == (ProviderCallStatus.SUBMITTED, REQUEST_ID)


@pytest.mark.parametrize(
    ("answers", "problem"),
    [
        ((status("completed", images=[]),), "completed without an image"),
        ((status("completed", images=[{"url": "http://cdn.example.com/x.jpg"}]),), "isn't HTTPS"),
        ((image_done(), file(b"")), "output file is empty"),
        ((image_done(), httpx.Response(403, text="expired")), "output is gone"),
        ((httpx.Response(404, json={"detail": "Not found"}),), "no longer has it"),
    ],
)
async def test_higgsfield_image_unusable_completed_request_fails_at_its_estimate(
    harness: Harness, answers: tuple[httpx.Response, ...], problem: str
) -> None:
    vendor = Vendor(accepted(), *answers)

    with pytest.raises(ProviderJobFailedError, match=problem):
        await harness.image(vendor.transport()).generate(_image())

    row = harness.only_row()
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.0032"))
    assert harness.cache_is_empty()


async def test_higgsfield_image_unreadable_output_fails_and_a_rerun_submits_again(
    harness: Harness,
) -> None:
    vendor = Vendor(*_done(), *_done())
    image = harness.image(vendor.transport(), UnreadableProbe())
    with pytest.raises(ProviderJobFailedError, match="isn't readable media"):
        await image.generate(_image())

    with pytest.raises(ProviderJobFailedError):
        await image.generate(_image())

    assert [r.method for r in vendor.requests].count("POST") == 2


async def test_higgsfield_image_without_ffprobe_leaves_the_job_open(harness: Harness) -> None:
    vendor = Vendor(*_done())

    with pytest.raises(MediaToolMissingError):
        await harness.image(vendor.transport(), MissingProbe()).generate(_image())

    row = harness.only_row()
    assert (row.status, row.job_id) == (ProviderCallStatus.SUBMITTED, REQUEST_ID)


async def test_higgsfield_image_refused_poll_other_than_gone_leaves_the_job_open(
    harness: Harness,
) -> None:
    vendor = Vendor(accepted(), httpx.Response(401, json={"detail": "Invalid credentials"}))

    with pytest.raises(ProviderRequestError, match="HTTP 401"):
        await harness.image(vendor.transport()).generate(_image())

    assert harness.only_row().status is ProviderCallStatus.SUBMITTED


async def test_higgsfield_image_refuses_a_submit_answer_without_a_usable_id(
    harness: Harness,
) -> None:
    vendor = Vendor(httpx.Response(200, json={"status": "queued", "request_id": "../../x"}))

    with pytest.raises(ProviderResponseError, match="isn't usable"):
        await harness.image(vendor.transport()).generate(_image())

    assert harness.only_row().status is ProviderCallStatus.FAILED


async def test_higgsfield_estimate_cost_is_the_call_image_reserves(harness: Harness) -> None:
    await harness.image(Vendor(*_done()).transport()).generate(_image())

    assert estimate_cost(harness.config, _image()) == harness.only_row().spec
