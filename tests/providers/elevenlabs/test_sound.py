import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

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
from brstudio.providers.base import GeneratedMedia, SoundRequest
from brstudio.providers.elevenlabs.audio import read_wav_info
from brstudio.providers.elevenlabs.common import MUSIC_TERMS, SFX_TERMS
from brstudio.providers.elevenlabs.sound import estimate_music_cost, estimate_sfx_cost
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.elevenlabs import smoke
from tests.providers.elevenlabs.harness import (
    LIVE_VCR,
    PRODUCTION,
    TEST_KEY,
    VCR,
    Harness,
    Vendor,
)
from tests.providers.elevenlabs.samples import (
    MUSIC_PROMPT,
    SFX_PROMPT,
    SFX_SECONDS,
    silent_pcm,
    silent_wav,
)


def _music(duration_s: float = 3.0, **extra: Any) -> SoundRequest:
    extra.setdefault("model_key", "elevenlabs_music")
    extra.setdefault("prompt", MUSIC_PROMPT)
    return SoundRequest(duration_s=duration_s, production_id=PRODUCTION, **extra)


def _sfx(duration_s: float = 1.5, **extra: Any) -> SoundRequest:
    extra.setdefault("model_key", "elevenlabs_sfx")
    extra.setdefault("prompt", SFX_PROMPT)
    return SoundRequest(duration_s=duration_s, production_id=PRODUCTION, **extra)


def _pcm(seconds: float = 3.0, channels: int = 2) -> httpx.Response:
    return httpx.Response(200, content=silent_pcm(seconds, channels=channels))


def _wav(seconds: float = 1.5, **wav: int) -> httpx.Response:
    return httpx.Response(200, content=silent_wav(seconds, **wav))


async def _make(
    harness: Harness, kind: str, request: SoundRequest, transport: httpx.MockTransport
) -> GeneratedMedia:
    """Run `request` on the music or the SFX adapter."""
    if kind == "music":
        return await harness.music(transport).compose(request)
    return await harness.sfx(transport).generate(request)


def _info(media: GeneratedMedia) -> tuple[int, int, float]:
    info = read_wav_info(media.path.read_bytes())
    return info.sample_rate_hz, info.channels, round(info.duration_s, 3)


# --- request mapping and response parsing (cassettes) --------------------------------------


def _recorded_music() -> SoundRequest:
    """What the live smoke run asked for, so its recording answers."""
    return _music(smoke.MUSIC_SECONDS, prompt=smoke.MUSIC_PROMPT)


async def test_elevenlabs_compose_wraps_the_pcm_as_48_khz_wav(harness: Harness) -> None:
    with LIVE_VCR.use_cassette(smoke.SOUND_CASSETTE):
        media = await harness.music().compose(_recorded_music())

    assert _info(media) == (48_000, 2, smoke.MUSIC_SECONDS)
    assert media.sha256 == sha256_file(media.path)
    assert media.duration_s == pytest.approx(smoke.MUSIC_SECONDS)


async def test_elevenlabs_generate_sfx_returns_the_wav_from_the_blob_cache(
    harness: Harness,
) -> None:
    with VCR.use_cassette("sfx.yaml"):
        media = await harness.sfx().generate(_sfx(SFX_SECONDS))

    assert media.path.read_bytes() == silent_wav(SFX_SECONDS)
    assert media.path.is_relative_to(harness.cache.root / "blobs")
    assert media.duration_s == pytest.approx(SFX_SECONDS)


async def test_elevenlabs_compose_carries_the_music_terms(harness: Harness) -> None:
    with LIVE_VCR.use_cassette(smoke.SOUND_CASSETTE):
        media = await harness.music().compose(_recorded_music())

    assert media.licence == MUSIC_TERMS
    assert media.licence.terms_url == "https://elevenlabs.io/music-terms"
    assert media.licence.commercial_ok


async def test_elevenlabs_generate_sfx_carries_the_creative_terms(harness: Harness) -> None:
    with VCR.use_cassette("sfx.yaml"):
        media = await harness.sfx().generate(_sfx(SFX_SECONDS))

    assert media.licence == SFX_TERMS
    assert media.licence.terms_url == "https://elevenlabs.io/creative-terms"


async def test_elevenlabs_compose_sends_an_instrumental_request_for_pcm(harness: Harness) -> None:
    vendor = Vendor(_pcm())

    await harness.music(vendor.transport()).compose(_music(3.0))

    [sent] = vendor.requests
    assert sent.url.path == "/v1/music"
    assert sent.url.params["output_format"] == "pcm_48000"
    assert sent.headers["xi-api-key"] == TEST_KEY
    assert json.loads(sent.content) == {
        "prompt": MUSIC_PROMPT,
        "music_length_ms": 3000,
        "model_id": "music_v2_5",
        "force_instrumental": True,
    }


async def test_elevenlabs_generate_sfx_sends_text_length_and_pinned_influence(
    harness: Harness,
) -> None:
    vendor = Vendor(_wav())

    await harness.sfx(vendor.transport()).generate(_sfx(1.5))

    [sent] = vendor.requests
    assert sent.url.path == "/v1/sound-generation"
    assert sent.url.params["output_format"] == "wav_48000"
    assert sent.headers["xi-api-key"] == TEST_KEY
    assert json.loads(sent.content) == {
        "text": SFX_PROMPT,
        "duration_seconds": 1.5,
        "model_id": "eleven_text_to_sound_v3",
        "prompt_influence": 0.3,
        "loop": False,
    }


async def test_elevenlabs_compose_reads_mono_pcm_too(harness: Harness) -> None:
    vendor = Vendor(_pcm(channels=1))

    media = await harness.music(vendor.transport()).compose(_music(3.0))

    assert _info(media) == (48_000, 1, 3.0)


# --- cost ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "seconds", "usd"), [("music", 3.0, "0.0075"), ("sfx", 1.5, "0.0030")]
)
async def test_elevenlabs_sound_records_the_notional_cost_per_second(
    harness: Harness, kind: str, seconds: float, usd: str
) -> None:
    reply, request = (
        (_pcm(seconds), _music(seconds)) if kind == "music" else (_wav(seconds), _sfx(seconds))
    )

    media = await _make(harness, kind, request, Vendor(reply).transport())

    row = harness.only_row()
    assert row.status is ProviderCallStatus.SUCCEEDED
    assert row.cost_usd == media.receipt.cost_usd == Decimal(usd)
    assert row.cost_source is CostSource.ESTIMATE


# --- cache and budget ----------------------------------------------------------------------


async def test_elevenlabs_compose_cache_hit_makes_no_http_call(harness: Harness) -> None:
    vendor = Vendor(_pcm())
    music = harness.music(vendor.transport())
    first = await music.compose(_music())

    again = await music.compose(_music())

    assert len(vendor.requests) == 1
    assert again.receipt.cached
    assert (again.path, again.sha256) == (first.path, first.sha256)


async def test_elevenlabs_generate_sfx_cache_hit_makes_no_http_call(harness: Harness) -> None:
    vendor = Vendor(_wav())
    sfx = harness.sfx(vendor.transport())
    await sfx.generate(_sfx())

    again = await sfx.generate(_sfx())

    assert len(vendor.requests) == 1
    assert again.receipt.cached


async def test_elevenlabs_generate_sfx_another_length_is_a_new_request(harness: Harness) -> None:
    vendor = Vendor(_wav(1.5), _wav(2.0))
    sfx = harness.sfx(vendor.transport())
    await sfx.generate(_sfx(1.5))

    await sfx.generate(_sfx(2.0))

    assert len(vendor.requests) == 2


@pytest.mark.parametrize("kind", ["music", "sfx"])
async def test_elevenlabs_sound_budget_blocks_before_any_http_call(
    tmp_path: Path, fake_keyring: InMemoryKeyring, kind: str
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.001")
    vendor = Vendor()

    request = _music(60.0) if kind == "music" else _sfx(30.0)

    with pytest.raises(BudgetExceededError):
        await _make(harness, kind, request, vendor.transport())

    assert vendor.requests == []
    assert harness.ledger.rows == {}


# --- refused before any call ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "request_", "error", "problem"),
    [
        ("music", _music(301.0), UnusableInputError, "longer than 'elevenlabs_music' makes"),
        ("music", _music(2.9), UnusableInputError, "shorter than 'elevenlabs_music' makes"),
        ("music", _music(prompt="  "), UnusableInputError, "needs a prompt"),
        ("music", _music(model_key="elevenlabs_tts"), UnusableModelError, "no price for audio"),
        ("sfx", _sfx(30.5), UnusableInputError, "longer than 'elevenlabs_sfx' makes"),
        ("sfx", _sfx(0.4), UnusableInputError, "shorter than 'elevenlabs_sfx' makes"),
        ("sfx", _sfx(model_key="openai_text"), UnusableModelError, "is a openai model"),
    ],
)
async def test_elevenlabs_sound_refuses_a_bad_request_before_reserving(
    harness: Harness, kind: str, request_: SoundRequest, error: type[Exception], problem: str
) -> None:
    vendor = Vendor()

    with pytest.raises(error, match=problem):
        await _make(harness, kind, request_, vendor.transport())

    assert vendor.requests == []
    assert harness.ledger.rows == {}


async def test_elevenlabs_sound_without_a_key_reserves_nothing(harness: Harness) -> None:
    harness.secrets = SecretStore(InMemoryKeyring())

    with pytest.raises(MissingSecretError):
        await harness.sfx(Vendor().transport()).generate(_sfx())

    assert harness.ledger.rows == {}


# --- retries -------------------------------------------------------------------------------


async def test_elevenlabs_compose_retries_after_what_the_server_asks(harness: Harness) -> None:
    busy = httpx.Response(429, headers={"Retry-After": "3"}, json={"detail": "busy"})
    vendor = Vendor(busy, _pcm())

    await harness.music(vendor.transport()).compose(_music())

    assert len(vendor.requests) == 2
    assert harness.clock.sleeps == [3.0]


async def test_elevenlabs_generate_sfx_retries_a_server_error(harness: Harness) -> None:
    vendor = Vendor(httpx.Response(502, text="bad gateway"), _wav())

    await harness.sfx(vendor.transport()).generate(_sfx())

    assert len(vendor.requests) == 2


@pytest.mark.parametrize("status", [400, 422])
async def test_elevenlabs_sound_does_not_retry_a_refused_request(
    harness: Harness, status: int
) -> None:
    vendor = Vendor(httpx.Response(status, json={"detail": [{"msg": "bad"}]}))

    with pytest.raises(ProviderRequestError, match=f"HTTP {status}"):
        await harness.music(vendor.transport()).compose(_music())

    assert len(vendor.requests) == 1
    assert harness.only_row().cost_usd == 0


# --- unusable audio ------------------------------------------------------------------------


async def test_elevenlabs_compose_refuses_pcm_of_the_wrong_length(harness: Harness) -> None:
    vendor = Vendor(_pcm(4.2, channels=1))  # 1.4x the 3 s asked for: neither mono nor stereo

    with pytest.raises(ProviderResponseError, match="fits neither mono nor stereo"):
        await harness.music(vendor.transport()).compose(_music(3.0))

    row = harness.only_row()
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.0075"))
    assert harness.cache_is_empty()


@pytest.mark.parametrize(
    ("response", "problem"),
    [
        (_wav(1.5, rate_hz=44_100), "44100 Hz, not 48000 Hz"),
        (httpx.Response(200, content=b"ID3\x04 an mp3"), "isn't usable WAV"),
    ],
)
async def test_elevenlabs_generate_sfx_refuses_unusable_audio_without_caching_it(
    harness: Harness, response: httpx.Response, problem: str
) -> None:
    vendor = Vendor(response)

    with pytest.raises(ProviderResponseError, match=problem):
        await harness.sfx(vendor.transport()).generate(_sfx())

    assert harness.only_row().status is ProviderCallStatus.FAILED
    assert harness.cache_is_empty()


@pytest.mark.parametrize(("kind", "read_s"), [("music", 600.0), ("sfx", 300.0)])
async def test_sound_waits_longer_for_music_than_for_an_effect(
    tmp_path: Path, fake_keyring: InMemoryKeyring, kind: str, read_s: float
) -> None:
    vendor = Vendor(_pcm(3.0) if kind == "music" else _wav(1.5))
    request = _music() if kind == "music" else _sfx()

    await _make(Harness(tmp_path, fake_keyring), kind, request, vendor.transport())

    [sent] = vendor.requests
    assert sent.extensions["timeout"]["read"] == read_s


async def test_elevenlabs_estimate_music_cost_is_the_call_compose_reserves(
    harness: Harness,
) -> None:
    with LIVE_VCR.use_cassette(smoke.SOUND_CASSETTE):
        await harness.music().compose(_recorded_music())

    assert estimate_music_cost(harness.config, _recorded_music()) == harness.only_row().spec


async def test_elevenlabs_estimate_sfx_cost_is_the_call_generate_reserves(
    harness: Harness,
) -> None:
    with VCR.use_cassette("sfx.yaml"):
        await harness.sfx().generate(_sfx(SFX_SECONDS))

    assert estimate_sfx_cost(harness.config, _sfx(SFX_SECONDS)) == harness.only_row().spec
