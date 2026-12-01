"""The ElevenLabs adapters on an in-memory ledger, a temp cache, a fake clock and a test key."""

import json
import random
from decimal import Decimal
from pathlib import Path

import httpx

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.cache import ResponseCache
from brstudio.providers.elevenlabs.aligner import ElevenLabsAligner
from brstudio.providers.elevenlabs.common import ElevenLabsConfig
from brstudio.providers.elevenlabs.sound import ElevenLabsMusic, ElevenLabsSfx
from brstudio.providers.elevenlabs.speech import ElevenLabsSpeech
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender, RetryPolicy
from tests.fakes.call_ledger import InMemoryCallLedger, Row
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.cassettes import cassette_vcr, live_cassette_vcr

PRODUCTION = 3
TEST_KEY = "el-test-not-a-real-key"
VCR = cassette_vcr("elevenlabs", serializer="yaml")
LIVE_VCR = live_cassette_vcr("elevenlabs", serializer="yaml")  # recorded by `make smoke-live`

_SOURCE = "https://elevenlabs.io/pricing/api"
REGISTRY = ModelRegistry.model_validate_json(
    json.dumps(
        {
            "models": {
                "elevenlabs_tts": {
                    "provider": "elevenlabs",
                    "model_id": "eleven_v4",
                    "billing": "subscription",
                    "prices": {"kchar": "0.08"},
                    "limits": {"max_chars": 10000},
                    "priced_at": "2026-11-30",
                    "source": _SOURCE,
                },
                # A speech model that applies voice speed (the shipped elevenlabs_tts, #121). The
                # elevenlabs_tts above, with no speed range, stands for one that ignores it (v4).
                "tts_with_speed": {
                    "provider": "elevenlabs",
                    "model_id": "eleven_multilingual_v2",
                    "billing": "subscription",
                    "prices": {"kchar": "0.08"},
                    "limits": {"max_chars": 10000, "min_speed": 0.7, "max_speed": 1.2},
                    "priced_at": "2026-12-01",
                    "source": _SOURCE,
                },
                "elevenlabs_align": {
                    "provider": "elevenlabs",
                    "model_id": "elevenlabs-forced-alignment",
                    "billing": "subscription",
                    "prices": {"audio_second": "0.0000612"},
                    "limits": {"max_chars": 675000},
                    "priced_at": "2026-11-30",
                    "source": _SOURCE,
                },
                "elevenlabs_music": {
                    "provider": "elevenlabs",
                    "model_id": "music_v2_5",
                    "billing": "subscription",
                    "prices": {"audio_second": "0.0025"},
                    "limits": {"min_clip_s": 3, "max_clip_s": 300},
                    "priced_at": "2026-11-30",
                    "source": _SOURCE,
                },
                "elevenlabs_sfx": {
                    "provider": "elevenlabs",
                    "model_id": "eleven_text_to_sound_v3",
                    "billing": "subscription",
                    "prices": {"audio_second": "0.002"},
                    "limits": {"min_clip_s": 0.5, "max_clip_s": 30},
                    "priced_at": "2026-11-30",
                    "source": _SOURCE,
                },
                "tts_without_a_kchar_price": {
                    "provider": "elevenlabs",
                    "model_id": "eleven_v4",
                    "billing": "subscription",
                    "prices": {"audio_second": "0.01"},
                    "priced_at": "2026-11-30",
                    "source": _SOURCE,
                },
                "openai_text": {
                    "provider": "openai",
                    "model_id": "gpt-x",
                    "billing": "metered",
                    "prices": {"input_mtok": "8", "output_mtok": "40"},
                    "priced_at": "2026-11-30",
                    "source": "https://example.org/pricing",
                },
            }
        }
    )
)


class Vendor:
    """A MockTransport handler answering each request with the next scripted response."""

    def __init__(self, *answers: httpx.Response) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        return self.answers.pop(0)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


class Harness:
    """Builds either adapter on shared fakes, so tests can look at the ledger and cache."""

    def __init__(self, tmp_path: Path, keyring: InMemoryKeyring, *, budget: str = "20") -> None:
        self.tmp_path = tmp_path
        self.clock = FakeClock()
        self.ledger = InMemoryCallLedger(budgets={PRODUCTION: Decimal(budget)})
        self.cache = ResponseCache(tmp_path / "_cache")
        self.secrets = SecretStore(keyring)
        self.secrets.store(SecretName.ELEVENLABS, Secret(TEST_KEY))
        self.pipeline = CallPipeline(cache=self.cache, ledger=self.ledger, clock=self.clock)
        self.config = ElevenLabsConfig(registry=REGISTRY)
        self.settings = Settings(offline=False, _env_file=None)

    def sender(self, transport: httpx.AsyncBaseTransport | None) -> RetryingSender:
        return RetryingSender(
            httpx.AsyncClient(transport=transport),
            provider=Provider.ELEVENLABS,
            clock=self.clock,
            policy=RetryPolicy(max_attempts=3),
            rng=random.Random(1),
        )

    def speech(self, transport: httpx.AsyncBaseTransport | None = None) -> ElevenLabsSpeech:
        return ElevenLabsSpeech(
            settings=self.settings,
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=self.sender(transport),
            cache=self.cache,
            config=self.config,
        )

    def music(self, transport: httpx.AsyncBaseTransport | None = None) -> ElevenLabsMusic:
        return ElevenLabsMusic(
            settings=self.settings,
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=self.sender(transport),
            cache=self.cache,
            config=self.config,
        )

    def sfx(self, transport: httpx.AsyncBaseTransport | None = None) -> ElevenLabsSfx:
        return ElevenLabsSfx(
            settings=self.settings,
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=self.sender(transport),
            cache=self.cache,
            config=self.config,
        )

    def aligner(self, transport: httpx.AsyncBaseTransport | None = None) -> ElevenLabsAligner:
        return ElevenLabsAligner(
            settings=self.settings,
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=self.sender(transport),
            config=self.config,
        )

    def only_row(self) -> Row:
        [row] = self.ledger.rows.values()
        return row

    def cache_is_empty(self) -> bool:
        return not any((self.cache.root / "responses").rglob("*.json"))
