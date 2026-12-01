"""The OpenAI smoke steps and checks, shared by the live test and the test replaying it."""

from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from brstudio.providers.base import Message, StructuredResult, TextRequest, TextResult
from brstudio.providers.openai.text import OpenAIText

CASSETTE: Final = "text_structured_web_search.json"
MODEL_KEY: Final = "openai_text_mini"
MAX_WEB_SEARCHES: Final = 2


class RingFacts(BaseModel):
    """Facts about a planet's rings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    planet: str = Field(description="The planet the rings belong to.")
    ring_count: int = Field(ge=0, description="How many main rings it has.")


@dataclass(frozen=True, slots=True)
class Results:
    text: TextResult
    facts: StructuredResult[RingFacts]
    searched: TextResult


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


async def run(adapter: OpenAIText, production_id: int) -> Results:
    """Plain text, structured output, then a web search with citations."""
    text = await adapter.generate(
        _ask("In one sentence: why do Saturn's rings shine?", production_id, max_output_tokens=2000)
    )
    facts = await adapter.generate_structured(
        _ask(
            "Give the planet and its number of main rings for Saturn.",
            production_id,
            max_output_tokens=2000,
        ),
        RingFacts,
    )
    searched = await adapter.generate(
        _ask(
            "Find one NASA web page about Cassini's study of Saturn's rings and cite it.",
            production_id,
            max_output_tokens=4000,
            web_search=True,
        )
    )
    return Results(text, facts, searched)


def check(results: Results) -> None:
    """What every smoke run must show."""
    assert results.text.text.strip()
    assert results.facts.value.planet.lower() == "saturn"
    assert results.searched.citations
    receipts = (results.text.receipt, results.facts.receipt, results.searched.receipt)
    assert all(r.cost_source is not None for r in receipts)
