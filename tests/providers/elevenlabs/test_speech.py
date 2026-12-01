import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from vcr.errors import CannotOverwriteExistingCassetteException

from brstudio.config.models import load_models
from brstudio.config.secrets import SecretStore
from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import (
    BudgetExceededError,
    MissingSecretError,
    ProviderRequestError,
    ProviderResponseError,
    UnusableInputError,
    UnusableModelError,
)
from brstudio.hashing import sha256_file
from brstudio.providers.base import SpeechRequest
from brstudio.providers.elevenlabs.common import SPEECH_TERMS
from brstudio.providers.elevenlabs.costs import speech_usd
from brstudio.providers.elevenlabs.speech import estimate_cost
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.elevenlabs.harness import PRODUCTION, TEST_KEY, VCR, Harness, Vendor
from tests.providers.elevenlabs.samples import (
    SPEECH_SECONDS,
    SPEECH_SETTINGS,
    SPEECH_TEXT,
    VOICE_ID,
    silent_wav,
)


def _request(text: str = SPEECH_TEXT, **extra: Any) -> SpeechRequest:
    extra.setdefault("model_key", "elevenlabs_tts")
    extra.setdefault("voice_id", VOICE_ID)
    extra.setdefault("settings", SPEECH_SETTINGS)
    return SpeechRequest(text=text, production_id=PRODUCTION, **extra)


def _audio(seconds: float = 0.5, **wav: int) -> httpx.Response:
    content = silent_wav(seconds, **wav)
    return httpx.Response(200, headers={"content-type": "audio/wav"}, content=content)


# --- request mapping and response parsing (cassette) --------------------------------------


async def test_elevenlabs_synthesize_returns_the_wav_from_the_blob_cache(
    harness: Harness,
) -> None:
    with VCR.use_cassette("speech.yaml"):
        media = await harness.speech().synthesize(_request())

    assert media.path.read_bytes() == silent_wav(SPEECH_SECONDS)
    assert media.sha256 == sha256_file(media.path)
    assert media.path.is_relative_to(harness.cache.root / "blobs")
    assert media.duration_s == pytest.approx(SPEECH_SECONDS)


async def test_elevenlabs_synthesize_carries_the_terms_it_was_made_under(
    harness: Harness,
) -> None:
    with VCR.use_cassette("speech.yaml"):
        media = await harness.speech().synthesize(_request())

    assert media.licence == SPEECH_TERMS
    assert media.licence.commercial_ok
    assert media.licence.terms_url == "https://elevenlabs.io/terms-of-use"


async def test_elevenlabs_synthesize_records_the_notional_cost_per_character(
    harness: Harness,
) -> None:
    with VCR.use_cassette("speech.yaml"):
        media = await harness.speech().synthesize(_request())

    row = harness.only_row()
    assert row.status is ProviderCallStatus.SUCCEEDED
    assert row.cost_usd == media.receipt.cost_usd == Decimal("0.0029")  # 36 chars at $0.08/1K
    assert row.cost_source is CostSource.ESTIMATE  # ElevenLabs reports no usage


async def test_elevenlabs_synthesize_sends_the_key_voice_format_and_settings(
    harness: Harness,
) -> None:
    vendor = Vendor(_audio())

    await harness.speech(vendor.transport()).synthesize(_request())

    [sent] = vendor.requests
    assert sent.url.path == f"/v1/text-to-speech/{VOICE_ID}"
    assert sent.url.params["output_format"] == "wav_48000"
    assert sent.headers["xi-api-key"] == TEST_KEY
    assert json.loads(sent.content) == {
        "text": SPEECH_TEXT,
        "model_id": "eleven_v4",
        "voice_settings": SPEECH_SETTINGS,
    }


async def test_elevenlabs_synthesize_refuses_a_request_no_cassette_holds(
    harness: Harness,
) -> None:
    with (
        VCR.use_cassette("speech.yaml"),
        pytest.raises(CannotOverwriteExistingCassetteException),
    ):
        await harness.speech().synthesize(_request("A different line."))


# --- cache and budget ----------------------------------------------------------------------


async def test_elevenlabs_synthesize_cache_hit_makes_no_http_call(harness: Harness) -> None:
    vendor = Vendor(_audio())
    speech = harness.speech(vendor.transport())
    first = await speech.synthesize(_request())

    again = await speech.synthesize(_request())

    assert len(vendor.requests) == 1
    assert again.receipt.cached
    assert again.receipt.cost_usd == 0
    assert (again.path, again.sha256, again.duration_s) == (
        first.path,
        first.sha256,
        first.duration_s,
    )


async def test_elevenlabs_synthesize_another_voice_setting_is_a_new_request(
    harness: Harness,
) -> None:
    vendor = Vendor(_audio(), _audio())
    speech = harness.speech(vendor.transport())
    await speech.synthesize(_request())

    await speech.synthesize(_request(settings={**SPEECH_SETTINGS, "stability": 0.6}))

    assert len(vendor.requests) == 2


async def test_elevenlabs_synthesize_budget_blocks_before_any_http_call(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.001")
    vendor = Vendor()

    with pytest.raises(BudgetExceededError):
        await harness.speech(vendor.transport()).synthesize(_request())

    assert vendor.requests == []
    assert harness.ledger.rows == {}


async def test_elevenlabs_synthesize_blob_lost_from_the_cache_says_how_to_ask_again(
    harness: Harness,
) -> None:
    vendor = Vendor(_audio())
    speech = harness.speech(vendor.transport())
    first = await speech.synthesize(_request())
    first.path.unlink()

    with pytest.raises(ProviderResponseError, match=r"audio is missing.*delete responses/"):
        await speech.synthesize(_request())


# --- refused before any call ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_", "error", "problem"),
    [
        (_request(voice_id="placeholder-narrator"), UnusableInputError, "placeholder"),
        (_request("x" * 10_001), UnusableInputError, "10001 characters.*at most 10000"),
        (_request(settings={"stabilty": 0.5}), UnusableInputError, "unknown voice settings"),
        (_request(model_key="openai_text"), UnusableModelError, "is a openai model"),
        (_request(model_key="tts_without_a_kchar_price"), UnusableModelError, "no price"),
        (
            _request(settings={**SPEECH_SETTINGS, "speed": 0.83}),
            UnusableInputError,
            "elevenlabs_tts.*doesn't apply voice speed",
        ),
        (
            _request(model_key="tts_with_speed", settings={**SPEECH_SETTINGS, "speed": 1.3}),
            UnusableInputError,
            "speaks at 0.7-1.2, not 1.3",
        ),
    ],
)
async def test_elevenlabs_synthesize_refuses_a_bad_request_before_reserving(
    harness: Harness, request_: SpeechRequest, error: type[Exception], problem: str
) -> None:
    vendor = Vendor()

    with pytest.raises(error, match=problem):
        await harness.speech(vendor.transport()).synthesize(request_)

    assert vendor.requests == []
    assert harness.ledger.rows == {}


async def test_elevenlabs_synthesize_without_a_key_reserves_nothing(harness: Harness) -> None:
    harness.secrets = SecretStore(InMemoryKeyring())

    with pytest.raises(MissingSecretError):
        await harness.speech(Vendor().transport()).synthesize(_request())

    assert harness.ledger.rows == {}


# --- retries -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "headers", "wait"),
    [(429, {"Retry-After": "2"}, 2.0), (503, {"Retry-After": "7"}, 7.0)],
)
async def test_elevenlabs_synthesize_retries_after_what_the_server_asks(
    harness: Harness, status: int, headers: dict[str, str], wait: float
) -> None:
    vendor = Vendor(httpx.Response(status, headers=headers, json={"detail": "busy"}), _audio())

    media = await harness.speech(vendor.transport()).synthesize(_request())

    assert len(vendor.requests) == 2
    assert harness.clock.sleeps == [wait]
    assert media.duration_s == pytest.approx(0.5)


@pytest.mark.parametrize("status", [400, 401, 422])
async def test_elevenlabs_synthesize_does_not_retry_a_refused_request(
    harness: Harness, status: int
) -> None:
    detail = {"detail": [{"loc": ["body", "text"], "msg": "bad", "type": "value_error"}]}
    vendor = Vendor(httpx.Response(status, json=detail))

    with pytest.raises(ProviderRequestError, match=f"HTTP {status}"):
        await harness.speech(vendor.transport()).synthesize(_request())

    assert len(vendor.requests) == 1
    row = harness.only_row()
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal(0))


# --- unusable audio ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "problem"),
    [
        (_audio(rate_hz=44_100), "44100 Hz, not 48000 Hz"),
        (httpx.Response(200, content=b"ID3\x04 an mp3"), "isn't usable WAV"),
        (_audio(0.0), "empty"),
    ],
)
async def test_elevenlabs_synthesize_refuses_unusable_audio_without_caching_it(
    harness: Harness, response: httpx.Response, problem: str
) -> None:
    vendor = Vendor(response)

    with pytest.raises(ProviderResponseError, match=problem):
        await harness.speech(vendor.transport()).synthesize(_request())

    row = harness.only_row()
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.0029"))
    assert harness.cache_is_empty()


async def test_elevenlabs_estimate_cost_is_the_call_synthesize_reserves(harness: Harness) -> None:
    with VCR.use_cassette("speech.yaml"):
        await harness.speech().synthesize(_request())

    assert estimate_cost(harness.config, _request()) == harness.only_row().spec


async def test_elevenlabs_synthesize_sends_the_speed_to_a_model_that_applies_it(
    harness: Harness,
) -> None:
    vendor = Vendor(_audio())
    request = _request(model_key="tts_with_speed", settings={**SPEECH_SETTINGS, "speed": 0.83})

    await harness.speech(vendor.transport()).synthesize(request)

    [sent] = vendor.requests
    body = json.loads(sent.content)
    assert (body["model_id"], body["voice_settings"]["speed"]) == ("eleven_multilingual_v2", 0.83)


def test_elevenlabs_estimate_cost_refuses_a_speed_the_model_ignores(harness: Harness) -> None:
    with pytest.raises(UnusableInputError, match="doesn't apply voice speed"):
        estimate_cost(harness.config, _request(settings={**SPEECH_SETTINGS, "speed": 0.83}))


def test_the_shipped_narration_model_costs_eight_cents_per_thousand_characters() -> None:
    spec = load_models().get("elevenlabs_tts")

    assert speech_usd(spec, "x" * 1000) == Decimal("0.0800")
