"""The ElevenLabs live smoke tests, each under $0.50 of notional plan usage.

- one short narration line, then aligning it (about 40 characters, $0.003 notional)
- a 3 s music bed (the API's shortest) and a 1 s sound effect ($0.01 notional)

Run them only on request:

    uv run pytest -m live --budget-usd 0.5 tests/providers/elevenlabs/test_live.py

They need the key in the Keychain (`uv run br secrets set elevenlabs`), with the Text to
Speech, Forced Alignment, Music and Sound Effects permissions, a paid plan that allows 48 kHz
audio, and Postgres. It speaks in the brand bible's primary voice once one is chosen; while
that's a placeholder it uses the voice from ElevenLabs' API reference examples. Calls are
recorded in the run's smoke production (`tests/live_ledger.py`), capped at --budget-usd for
the whole run, and into `tests/cassettes/elevenlabs/live/`, which the replay tests use.
"""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.brand.bible import DEFAULT_PATH, load_brand_bible
from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.base import AlignRequest, SoundRequest, SpeechRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.elevenlabs.aligner import ElevenLabsAligner
from brstudio.providers.elevenlabs.audio import read_wav_info
from brstudio.providers.elevenlabs.common import RETRY_POLICY, ElevenLabsConfig
from brstudio.providers.elevenlabs.sound import ElevenLabsMusic, ElevenLabsSfx
from brstudio.providers.elevenlabs.speech import ElevenLabsSpeech
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.cassettes import recording_vcr
from tests.providers.elevenlabs.smoke import (
    MUSIC_PROMPT,
    MUSIC_SECONDS,
    SFX_PROMPT,
    SFX_SECONDS,
    SOUND_CASSETTE,
    SPEECH_CASSETTE,
    TEXT,
)

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
REPO = Path(__file__).resolve().parents[3]
DOCS_EXAMPLE_VOICE = "JBFqnCBsd6RMkjVDRZzb"  # the voice in ElevenLabs' text-to-speech examples
RECORD = recording_vcr("elevenlabs", serializer="yaml")
# Music may take up to its 600 s read timeout; the client allows that much.
CLIENT_TIMEOUT = httpx.Timeout(600.0, connect=10.0)


def _voice() -> tuple[str, dict[str, float]]:
    voice = load_brand_bible(REPO / DEFAULT_PATH).narrator.primary
    if voice.is_placeholder:
        return DOCS_EXAMPLE_VOICE, {}
    return voice.voice_id, voice.settings.model_dump()


class _Kit:
    """What every ElevenLabs adapter here shares, on the run's ledger."""

    def __init__(self, tmp_path: Path, live: LiveLedger, secrets: SecretStore) -> None:
        self.clock = SystemClock()
        self.cache = ResponseCache(tmp_path / "_cache")
        self.pipeline = CallPipeline(cache=self.cache, ledger=live.ledger, clock=self.clock)
        self.config = ElevenLabsConfig(registry=load_models())
        self.settings = Settings(offline=False, _env_file=None)
        self.secrets = secrets

    def sender(self, client: httpx.AsyncClient) -> RetryingSender:
        return RetryingSender(
            client, provider=Provider.ELEVENLABS, clock=self.clock, policy=RETRY_POLICY
        )


async def test_live_elevenlabs_speaks_and_aligns_a_line(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    before = await live_ledger.spent()
    kit = _Kit(tmp_path, live_ledger, live_secrets)
    production = live_ledger.production_id
    voice_id, voice_settings = _voice()

    with RECORD.use_cassette(SPEECH_CASSETTE):
        async with httpx.AsyncClient(timeout=CLIENT_TIMEOUT) as client:
            sender = kit.sender(client)
            speech = ElevenLabsSpeech(
                settings=kit.settings,
                secrets=kit.secrets,
                pipeline=kit.pipeline,
                sender=sender,
                cache=kit.cache,
                config=kit.config,
            )
            aligner = ElevenLabsAligner(
                settings=kit.settings,
                secrets=kit.secrets,
                pipeline=kit.pipeline,
                sender=sender,
                config=kit.config,
            )
            media = await speech.synthesize(
                SpeechRequest("elevenlabs_tts", TEXT, voice_id, voice_settings, production)
            )
            aligned = await aligner.align(
                AlignRequest("elevenlabs_align", media.path, TEXT, production)
            )

    assert media.duration_s is not None
    assert media.duration_s > 1.0
    assert [w.text for w in aligned.words] == TEXT.split()
    assert aligned.words[-1].end_s <= media.duration_s
    assert await live_ledger.spent() - before < SMOKE_CAP_USD


async def test_live_elevenlabs_composes_a_music_bed_and_an_effect(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    before = await live_ledger.spent()
    kit = _Kit(tmp_path, live_ledger, live_secrets)
    production = live_ledger.production_id

    with RECORD.use_cassette(SOUND_CASSETTE):
        async with httpx.AsyncClient(timeout=CLIENT_TIMEOUT) as client:
            sender = kit.sender(client)
            composer = ElevenLabsMusic(
                settings=kit.settings,
                secrets=kit.secrets,
                pipeline=kit.pipeline,
                sender=sender,
                cache=kit.cache,
                config=kit.config,
            )
            foley = ElevenLabsSfx(
                settings=kit.settings,
                secrets=kit.secrets,
                pipeline=kit.pipeline,
                sender=sender,
                cache=kit.cache,
                config=kit.config,
            )
            music = await composer.compose(
                SoundRequest("elevenlabs_music", MUSIC_PROMPT, MUSIC_SECONDS, production)
            )
            effect = await foley.generate(
                SoundRequest("elevenlabs_sfx", SFX_PROMPT, SFX_SECONDS, production)
            )

    for media, seconds in ((music, MUSIC_SECONDS), (effect, SFX_SECONDS)):
        info = read_wav_info(media.path.read_bytes())
        assert info.sample_rate_hz == 48_000
        assert media.duration_s is not None
        assert media.duration_s >= seconds * 0.8
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
