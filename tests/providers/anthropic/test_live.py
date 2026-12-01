"""The Anthropic live smoke test: one real critique of text and an image, capped at $0.50.

Run it only on request (it costs money, about $0.01):

    uv run pytest -m live --budget-usd 0.5 tests/providers/anthropic/test_live.py

It needs the key in the Keychain (`uv run br secrets set anthropic`) and Postgres. Its call is
recorded in the run's smoke production (`tests/live_ledger.py`), capped at --budget-usd for
the whole run; this test's own share is asserted under SMOKE_CAP_USD at the end. The call is
recorded into `tests/cassettes/anthropic/live/`, which `test_recorded.py` replays.
"""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.anthropic.critic import AnthropicConfig, AnthropicCritic
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.anthropic import smoke
from tests.providers.cassettes import recording_vcr

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
RECORD = recording_vcr("anthropic")


async def test_live_anthropic_critique_with_an_image(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    before = await live_ledger.spent()
    clock = SystemClock()
    pipeline = CallPipeline(
        cache=ResponseCache(tmp_path / "_cache"), ledger=live_ledger.ledger, clock=clock
    )

    with RECORD.use_cassette(smoke.CASSETTE):
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0)) as client:
            critic = AnthropicCritic(
                settings=Settings(offline=False, _env_file=None),
                secrets=live_secrets,
                pipeline=pipeline,
                sender=RetryingSender(client, provider=Provider.ANTHROPIC, clock=clock),
                config=AnthropicConfig(registry=load_models(), effort=smoke.EFFORT),
            )
            result = await smoke.run(critic, live_ledger.production_id, tmp_path)

    smoke.check(result)
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
