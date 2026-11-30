"""The OpenAI live smoke test: real calls on the cheapest model, capped at $0.50.

Run it only on request (it costs money):

    uv run pytest -m live --budget-usd 0.5 tests/providers/openai/test_live.py

It needs the key in the Keychain (`uv run br secrets set openai`). Its spending is held to
the lower of --budget-usd and SMOKE_CAP_USD by an in-memory ledger, and asserted at the end.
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
from tests.fakes.call_ledger import InMemoryCallLedger

pytestmark = pytest.mark.live

SMOKE_CAP_USD = Decimal("0.50")
MODEL_KEY = "openai_text_mini"
PRODUCTION = 1


class RingFacts(BaseModel):
    """Facts about a planet's rings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    planet: str = Field(description="The planet the rings belong to.")
    ring_count: int = Field(ge=0, description="How many main rings it has.")


def _ask(text: str, *, max_output_tokens: int, web_search: bool = False) -> TextRequest:
    return TextRequest(
        model_key=MODEL_KEY,
        messages=(Message("user", text),),
        production_id=PRODUCTION,
        max_output_tokens=max_output_tokens,
        web_search=web_search,
    )


async def test_live_openai_text_structured_and_web_search(
    tmp_path: Path, live_budget_usd: Decimal, live_secrets: SecretStore
) -> None:
    ledger = InMemoryCallLedger(budgets={PRODUCTION: min(live_budget_usd, SMOKE_CAP_USD)})
    clock = SystemClock()
    pipeline = CallPipeline(cache=ResponseCache(tmp_path / "_cache"), ledger=ledger, clock=clock)

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        adapter = OpenAIText(
            settings=Settings(offline=False, _env_file=None),
            secrets=live_secrets,
            pipeline=pipeline,
            sender=RetryingSender(client, provider=Provider.OPENAI, clock=clock),
            config=OpenAIConfig(registry=load_models(), max_web_searches=2),
        )
        text = await adapter.generate(
            _ask("In one sentence: why do Saturn's rings shine?", max_output_tokens=2000)
        )
        facts = await adapter.generate_structured(
            _ask(
                "Give the planet and its number of main rings for Saturn.", max_output_tokens=2000
            ),
            RingFacts,
        )
        searched = await adapter.generate(
            _ask(
                "Find one NASA web page about Cassini's study of Saturn's rings and cite it.",
                max_output_tokens=4000,
                web_search=True,
            )
        )

    assert text.text.strip()
    assert facts.value.planet.lower() == "saturn"
    assert searched.citations
    assert all(r.cost_source is not None for r in (text.receipt, facts.receipt, searched.receipt))
    assert await ledger.spent(PRODUCTION) < SMOKE_CAP_USD
