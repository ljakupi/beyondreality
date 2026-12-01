"""The OpenAI live smoke test: real calls on the cheapest model, capped at $0.50.

Run it only on request (it costs money):

    uv run pytest -m live --budget-usd 0.5 tests/providers/openai/test_live.py

It needs the key in the Keychain (`uv run br secrets set openai`) and Postgres. Its calls are
recorded in the run's smoke production (`tests/live_ledger.py`), capped at --budget-usd for
the whole run; this test's own share is asserted under SMOKE_CAP_USD at the end. The calls are
recorded into `tests/cassettes/openai/live/`, which `test_recorded.py` replays.
"""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.openai.text import OpenAIConfig, OpenAIText
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.cassettes import recording_vcr
from tests.providers.openai import smoke

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
RECORD = recording_vcr("openai")


async def test_live_openai_text_structured_and_web_search(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    before = await live_ledger.spent()
    clock = SystemClock()
    pipeline = CallPipeline(
        cache=ResponseCache(tmp_path / "_cache"), ledger=live_ledger.ledger, clock=clock
    )

    with RECORD.use_cassette(smoke.CASSETTE):
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
            adapter = OpenAIText(
                settings=Settings(offline=False, _env_file=None),
                secrets=live_secrets,
                pipeline=pipeline,
                sender=RetryingSender(client, provider=Provider.OPENAI, clock=clock),
                config=OpenAIConfig(
                    registry=load_models(), max_web_searches=smoke.MAX_WEB_SEARCHES
                ),
            )
            results = await smoke.run(adapter, live_ledger.production_id)

    smoke.check(results)
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
