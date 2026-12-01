"""The Anthropic live smoke run, replayed offline from its recording (`make smoke-live`)."""

from decimal import Decimal
from pathlib import Path

import httpx

from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.anthropic.critic import AnthropicConfig, AnthropicCritic
from brstudio.providers.cache import ResponseCache
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.fakes.call_ledger import InMemoryCallLedger
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.anthropic import smoke
from tests.providers.cassettes import live_cassette_vcr

PRODUCTION = 1
REPLAY = live_cassette_vcr("anthropic")


async def test_recorded_anthropic_smoke_run_replays_offline(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    secrets = SecretStore(fake_keyring)
    secrets.store(SecretName.ANTHROPIC, Secret("sk-ant-test-not-a-real-key"))
    clock = FakeClock()
    ledger = InMemoryCallLedger(budgets={PRODUCTION: Decimal(5)})
    pipeline = CallPipeline(cache=ResponseCache(tmp_path / "_cache"), ledger=ledger, clock=clock)

    with REPLAY.use_cassette(smoke.CASSETTE):
        async with httpx.AsyncClient() as client:
            critic = AnthropicCritic(
                settings=Settings(offline=False, _env_file=None),
                secrets=secrets,
                pipeline=pipeline,
                sender=RetryingSender(client, provider=Provider.ANTHROPIC, clock=clock),
                config=AnthropicConfig(registry=load_models(), effort=smoke.EFFORT),
            )
            result = await smoke.run(critic, PRODUCTION, tmp_path)

    smoke.check(result)
