"""The ElevenLabs live smoke test: one real narration line, then aligning it, capped at $0.50.

Run it only on request (it uses about 70 characters of the plan, a notional $0.006):

    uv run pytest -m live --budget-usd 0.5 tests/providers/elevenlabs/test_live.py

It needs the key in the Keychain (`uv run br secrets set elevenlabs`) and a paid plan that
allows 48 kHz WAV. It speaks in the brand bible's primary voice once one is chosen; while that's
a placeholder it uses the voice from ElevenLabs' API reference examples. Its notional spending
is held to the lower of --budget-usd and SMOKE_CAP_USD by an in-memory ledger.
"""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.brand.bible import DEFAULT_PATH, load_brand_bible
from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.base import AlignRequest, SpeechRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.elevenlabs.aligner import ElevenLabsAligner
from brstudio.providers.elevenlabs.common import ElevenLabsConfig
from brstudio.providers.elevenlabs.speech import ElevenLabsSpeech
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.fakes.call_ledger import InMemoryCallLedger

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
PRODUCTION = 1
REPO = Path(__file__).resolve().parents[3]
DOCS_EXAMPLE_VOICE = "JBFqnCBsd6RMkjVDRZzb"  # the voice in ElevenLabs' text-to-speech examples
TEXT = "Saturn's rings are mostly water ice, and they may be younger than the dinosaurs."


def _voice() -> tuple[str, dict[str, float]]:
    voice = load_brand_bible(REPO / DEFAULT_PATH).narrator.primary
    if voice.is_placeholder:
        return DOCS_EXAMPLE_VOICE, {}
    return voice.voice_id, voice.settings.model_dump()


async def test_live_elevenlabs_speaks_and_aligns_a_line(
    tmp_path: Path, live_budget_usd: Decimal, live_secrets: SecretStore
) -> None:
    ledger = InMemoryCallLedger(budgets={PRODUCTION: min(live_budget_usd, SMOKE_CAP_USD)})
    clock = SystemClock()
    cache = ResponseCache(tmp_path / "_cache")
    pipeline = CallPipeline(cache=cache, ledger=ledger, clock=clock)
    config = ElevenLabsConfig(registry=load_models())
    settings = Settings(offline=False, _env_file=None)
    voice_id, voice_settings = _voice()

    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0)) as client:
        sender = RetryingSender(client, provider=Provider.ELEVENLABS, clock=clock)
        speech = ElevenLabsSpeech(
            settings=settings,
            secrets=live_secrets,
            pipeline=pipeline,
            sender=sender,
            cache=cache,
            config=config,
        )
        aligner = ElevenLabsAligner(
            settings=settings, secrets=live_secrets, pipeline=pipeline, sender=sender, config=config
        )
        media = await speech.synthesize(
            SpeechRequest("elevenlabs_tts", TEXT, voice_id, voice_settings, PRODUCTION)
        )
        aligned = await aligner.align(
            AlignRequest("elevenlabs_align", media.path, TEXT, PRODUCTION)
        )

    assert media.duration_s is not None
    assert media.duration_s > 1.0
    assert [w.text for w in aligned.words] == TEXT.split()
    assert aligned.words[-1].end_s <= media.duration_s
    assert await ledger.spent(PRODUCTION) < SMOKE_CAP_USD
