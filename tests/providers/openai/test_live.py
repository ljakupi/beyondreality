"""The OpenAI live smoke test: real calls on the cheapest model, capped at $0.50.

Run it only on request (it costs money):

    uv run pytest -m live --budget-usd 0.5 tests/providers/openai/test_live.py

It needs the key in the Keychain (`uv run br secrets set openai`) and Postgres. Its calls are
recorded in the run's smoke production (`tests/live_ledger.py`), capped at --budget-usd for
the whole run; this test's own share is asserted under SMOKE_CAP_USD at the end. The calls are
recorded into `tests/cassettes/openai/live/`.
"""

from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, Field

from brstudio.config.models import Provider, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.providers.base import Message, TextRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.clock import SystemClock
from brstudio.providers.openai.text import OpenAIConfig, OpenAIText
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender
from tests.live_ledger import LiveLedger
from tests.providers.cassettes import recording_vcr

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
MODEL_KEY = "openai_text_mini"
CASSETTE = "text_structured_web_search.json"
RECORD = recording_vcr("openai")


class RingFacts(BaseModel):
    """Facts about a planet's rings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    planet: str = Field(description="The planet the rings belong to.")
    ring_count: int = Field(ge=0, description="How many main rings it has.")


def _ask(
    text: str, production_id: int, *, max_output_tokens: int, web_search: bool = False
) -> TextRequest:
    return TextRequest(
        model_key=MODEL_KEY,
        messages=(Message("user", text),),
        production_id=production_id,
        max_output_tokens=max_output_tokens,
        web_search=web_search,
    )


async def test_live_openai_text_structured_and_web_search(
    tmp_path: Path, live_ledger: LiveLedger, live_secrets: SecretStore
) -> None:
    production = live_ledger.production_id
    before = await live_ledger.spent()
    clock = SystemClock()
    pipeline = CallPipeline(
        cache=ResponseCache(tmp_path / "_cache"), ledger=live_ledger.ledger, clock=clock
    )

    with RECORD.use_cassette(CASSETTE):
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
            adapter = OpenAIText(
                settings=Settings(offline=False, _env_file=None),
                secrets=live_secrets,
                pipeline=pipeline,
                sender=RetryingSender(client, provider=Provider.OPENAI, clock=clock),
                config=OpenAIConfig(registry=load_models(), max_web_searches=2),
            )
            text = await adapter.generate(
                _ask(
                    "In one sentence: why do Saturn's rings shine?",
                    production,
                    max_output_tokens=2000,
                )
            )
            facts = await adapter.generate_structured(
                _ask(
                    "Give the planet and its number of main rings for Saturn.",
                    production,
                    max_output_tokens=2000,
                ),
                RingFacts,
            )
            searched = await adapter.generate(
                _ask(
                    "Find one NASA web page about Cassini's study of Saturn's rings and cite it.",
                    production,
                    max_output_tokens=4000,
                    web_search=True,
                )
            )

    assert text.text.strip()
    assert facts.value.planet.lower() == "saturn"
    assert searched.citations
    assert all(r.cost_source is not None for r in (text.receipt, facts.receipt, searched.receipt))
    assert await live_ledger.spent() - before < SMOKE_CAP_USD
