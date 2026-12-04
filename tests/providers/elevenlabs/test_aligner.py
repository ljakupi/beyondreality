import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from brstudio.config.secrets import SecretStore
from brstudio.contracts.alignment import Alignment
from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import (
    BudgetExceededError,
    MissingSecretError,
    ProviderRequestError,
    ProviderResponseError,
    UnusableInputError,
    UnusableModelError,
)
from brstudio.providers.base import AlignRequest, AlignResult
from brstudio.providers.elevenlabs.aligner import estimate_cost
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.elevenlabs.harness import PRODUCTION, TEST_KEY, VCR, Harness, Vendor
from tests.providers.elevenlabs.samples import ALIGN_SECONDS, ALIGN_TEXT, align_wav, silent_wav

SPOKEN = [
    ("Saturn's", 0.08, 0.52),
    ("rings", 0.56, 0.9),
    ("are", 0.94, 1.08),
    ("mostly", 1.12, 1.45),
    ("water", 1.48, 1.74),
    ("ice.", 1.78, 2.0),
]


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    path = tmp_path / "narration.wav"
    path.write_bytes(align_wav())
    return path


def _request(audio: Path, text: str = ALIGN_TEXT, **extra: Any) -> AlignRequest:
    extra.setdefault("model_key", "elevenlabs_align")
    return AlignRequest(audio=audio, text=text, production_id=PRODUCTION, **extra)


def _aligned(*words: tuple[str, float, float], loss: float = 0.1) -> httpx.Response:
    body = {
        "characters": [],
        "words": [{"text": t, "start": s, "end": e, "loss": loss} for t, s, e in words],
        "loss": loss,
    }
    return httpx.Response(200, json=body)


# --- request mapping and response parsing (cassette) --------------------------------------


async def test_elevenlabs_align_returns_each_spoken_word_without_the_gaps(
    harness: Harness, audio: Path
) -> None:
    with VCR.use_cassette("align.yaml"):
        result = await harness.aligner().align(_request(audio))

    assert [(w.text, w.start_s, w.end_s) for w in result.words] == SPOKEN


async def test_elevenlabs_align_carries_the_alignment_loss(harness: Harness, audio: Path) -> None:
    with VCR.use_cassette("align.yaml"):
        result = await harness.aligner().align(_request(audio))

    assert result.loss == pytest.approx(0.12)


def _as_contract(result: AlignResult, duration_s: float) -> Alignment:
    """What the narration stage builds: every word on one script line."""
    words = [
        {"text": w.text, "start_s": w.start_s, "end_s": w.end_s, "line_id": "l01"}
        for w in result.words
    ]
    document = {"schema_version": "1.0", "duration_s": duration_s, "words": words}
    return Alignment.model_validate_json(json.dumps(document))


async def test_elevenlabs_align_result_becomes_an_alignment_contract(
    harness: Harness, audio: Path
) -> None:
    with VCR.use_cassette("align.yaml"):
        result = await harness.aligner().align(_request(audio))

    alignment = _as_contract(result, ALIGN_SECONDS)

    assert [w.text for w in alignment.words] == ALIGN_TEXT.split()


async def test_elevenlabs_align_fits_audio_that_isnt_a_whole_millisecond_long(
    harness: Harness, tmp_path: Path
) -> None:
    path = tmp_path / "odd.wav"
    path.write_bytes(silent_wav(1.0006, rate_hz=10_000, sample_bytes=1))  # 10,006 samples
    duration = 1.0006  # rounding to milliseconds would give 1.001, past the audio
    vendor = Vendor(_aligned(("water", 0.1, 0.6), ("ice.", 0.6, duration)))

    result = await harness.aligner(vendor.transport()).align(_request(path, "water ice."))

    assert _as_contract(result, duration).words[-1].end_s <= duration


async def test_elevenlabs_align_records_the_notional_cost_per_audio_second(
    harness: Harness, audio: Path
) -> None:
    with VCR.use_cassette("align.yaml"):
        result = await harness.aligner().align(_request(audio))

    row = harness.only_row()
    assert row.status is ProviderCallStatus.SUCCEEDED
    assert row.cost_usd == result.receipt.cost_usd == Decimal("0.0002")  # 2 s at $0.22/hour
    assert row.cost_source is CostSource.ESTIMATE


async def test_elevenlabs_align_sends_the_key_audio_and_text_as_multipart(
    harness: Harness, audio: Path
) -> None:
    vendor = Vendor(_aligned(("Saturn's", 0.1, 0.5)))

    await harness.aligner(vendor.transport()).align(_request(audio))

    [sent] = vendor.requests
    assert sent.url.path == "/v1/forced-alignment"
    assert sent.headers["xi-api-key"] == TEST_KEY
    assert sent.headers["content-type"].startswith("multipart/form-data; boundary=brstudio-")
    assert b'name="text"\r\n\r\n' + ALIGN_TEXT.encode() in sent.content
    assert b'name="file"; filename="narration.wav"' in sent.content
    assert align_wav() in sent.content


# --- cache and budget ----------------------------------------------------------------------


async def test_elevenlabs_align_cache_hit_makes_no_http_call(harness: Harness, audio: Path) -> None:
    vendor = Vendor(_aligned(("Saturn's", 0.1, 0.5)))
    aligner = harness.aligner(vendor.transport())
    first = await aligner.align(_request(audio))

    again = await aligner.align(_request(audio))

    assert len(vendor.requests) == 1
    assert again.receipt.cached
    assert again.words == first.words


async def test_elevenlabs_align_other_audio_is_a_new_request(
    harness: Harness, audio: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other.wav"
    other.write_bytes(silent_wav(1.0, rate_hz=8_000, sample_bytes=1))
    vendor = Vendor(_aligned(("Saturn's", 0.1, 0.5)), _aligned(("Saturn's", 0.1, 0.5)))
    aligner = harness.aligner(vendor.transport())
    await aligner.align(_request(audio))

    await aligner.align(_request(other))

    assert len(vendor.requests) == 2


async def test_elevenlabs_align_budget_blocks_before_any_http_call(
    tmp_path: Path, fake_keyring: InMemoryKeyring, audio: Path
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.0001")
    vendor = Vendor()

    with pytest.raises(BudgetExceededError):
        await harness.aligner(vendor.transport()).align(_request(audio))

    assert vendor.requests == []
    assert harness.ledger.rows == {}


# --- refused before any call ---------------------------------------------------------------


async def test_elevenlabs_align_refuses_audio_that_isnt_wav(
    harness: Harness, tmp_path: Path
) -> None:
    mp3 = tmp_path / "narration.mp3"
    mp3.write_bytes(b"ID3\x04 an mp3")
    vendor = Vendor()

    with pytest.raises(UnusableInputError, match="not usable WAV"):
        await harness.aligner(vendor.transport()).align(_request(mp3))

    assert vendor.requests == []
    assert harness.ledger.rows == {}


@pytest.mark.parametrize(
    ("extra", "error", "problem"),
    [
        ({"text": "  "}, UnusableInputError, "needs the text"),
        ({"model_key": "elevenlabs_tts"}, UnusableModelError, "no price for audio_second"),
        ({"model_key": "openai_text"}, UnusableModelError, "is a openai model"),
    ],
)
async def test_elevenlabs_align_refuses_a_bad_request_before_reserving(
    harness: Harness, audio: Path, extra: dict[str, str], error: type[Exception], problem: str
) -> None:
    vendor = Vendor()

    with pytest.raises(error, match=problem):
        await harness.aligner(vendor.transport()).align(_request(audio, **extra))

    assert vendor.requests == []
    assert harness.ledger.rows == {}


async def test_elevenlabs_align_without_a_key_reserves_nothing(
    harness: Harness, audio: Path
) -> None:
    harness.secrets = SecretStore(InMemoryKeyring())

    with pytest.raises(MissingSecretError):
        await harness.aligner(Vendor().transport()).align(_request(audio))

    assert harness.ledger.rows == {}


# --- retries -------------------------------------------------------------------------------


async def test_elevenlabs_align_retries_a_server_error(harness: Harness, audio: Path) -> None:
    vendor = Vendor(httpx.Response(500, json={"detail": "oops"}), _aligned(("Saturn's", 0.1, 0.5)))

    result = await harness.aligner(vendor.transport()).align(_request(audio))

    assert len(vendor.requests) == 2
    assert len(harness.clock.sleeps) == 1
    assert [w.text for w in result.words] == ["Saturn's"]


async def test_elevenlabs_align_does_not_retry_a_refused_request(
    harness: Harness, audio: Path
) -> None:
    vendor = Vendor(httpx.Response(400, json={"detail": {"status": "invalid_audio"}}))

    with pytest.raises(ProviderRequestError, match="HTTP 400"):
        await harness.aligner(vendor.transport()).align(_request(audio))

    assert len(vendor.requests) == 1
    assert harness.only_row().cost_usd == 0


# --- unusable answers ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "problem"),
    [
        (_aligned(("rings", 0.5, 1.0), ("ice", 0.2, 0.4)), "before the previous word"),
        (_aligned(("ice", 0.5, 9.0)), "after the audio ends"),
        (_aligned((" ", 0.0, 0.1)), "no words"),
        (httpx.Response(200, json={"words": "none"}), "unexpected response"),
        (httpx.Response(200, content=b"<html>"), "unexpected response"),
    ],
)
async def test_elevenlabs_align_refuses_unusable_timings_without_caching_them(
    harness: Harness, audio: Path, response: httpx.Response, problem: str
) -> None:
    vendor = Vendor(response)

    with pytest.raises(ProviderResponseError, match=problem):
        await harness.aligner(vendor.transport()).align(_request(audio))

    row = harness.only_row()
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.0002"))
    assert harness.cache_is_empty()


async def test_elevenlabs_align_unreadable_cache_entry_says_how_to_ask_again(
    harness: Harness, audio: Path
) -> None:
    vendor = Vendor(_aligned(("Saturn's", 0.1, 0.5)))
    aligner = harness.aligner(vendor.transport())
    first = await aligner.align(_request(audio))
    harness.cache.put_json(first.receipt.request_hash, {"words": []})

    with pytest.raises(ProviderResponseError, match="delete responses/"):
        await aligner.align(_request(audio))


async def test_elevenlabs_estimate_cost_is_the_call_align_reserves(
    harness: Harness, audio: Path
) -> None:
    with VCR.use_cassette("align.yaml"):
        await harness.aligner().align(_request(audio))

    assert estimate_cost(harness.config, _request(audio)) == harness.only_row().spec
