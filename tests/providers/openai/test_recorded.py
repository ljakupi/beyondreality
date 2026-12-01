"""The OpenAI live smoke run, replayed offline from its recording (`make smoke-live`)."""

from decimal import Decimal
from pathlib import Path

import httpx

from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.cache import ResponseCache
from brstudio.providers.openai.text import OpenAIConfig, OpenAIText
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.fakes.call_ledger import InMemoryCallLedger
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.cassettes import live_cassette_vcr
from tests.providers.openai import smoke

PRODUCTION = 1
REPLAY = live_cassette_vcr("openai")


async def test_recorded_openai_smoke_run_replays_offline(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    secrets = SecretStore(fake_keyring)
    secrets.store(SecretName.OPENAI, Secret("sk-test-not-a-real-key"))
    clock = FakeClock()
    ledger = InMemoryCallLedger(budgets={PRODUCTION: Decimal(5)})
    pipeline = CallPipeline(cache=ResponseCache(tmp_path / "_cache"), ledger=ledger, clock=clock)

    with REPLAY.use_cassette(smoke.CASSETTE):
        async with httpx.AsyncClient() as client:
            adapter = OpenAIText(
                settings=Settings(offline=False, _env_file=None),
                secrets=secrets,
                pipeline=pipeline,
                sender=RetryingSender(client, provider=Provider.OPENAI, clock=clock),
                config=OpenAIConfig(
                    registry=load_models(), max_web_searches=smoke.MAX_WEB_SEARCHES
                ),
            )
            results = await smoke.run(adapter, PRODUCTION)

    smoke.check(results)
