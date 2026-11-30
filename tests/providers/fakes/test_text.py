from decimal import Decimal

import pytest
from pydantic import BaseModel

from brstudio.contracts.base import Artifact
from brstudio.contracts.fact_check import FactCheckReport
from brstudio.contracts.gate import GateResult
from brstudio.contracts.registry import ARTIFACTS
from brstudio.contracts.samples import load_sample
from brstudio.contracts.script import Script
from brstudio.errors import FakeProviderError
from brstudio.providers.base import CriticRequest, Message, TextRequest
from brstudio.providers.fakes.text import FakeCritic, FakeTextLLM


class Unknown(BaseModel):
    answer: str


def _request(text: str = "Write about rings", *, web_search: bool = False) -> TextRequest:
    return TextRequest("script_writer", (Message("user", text),), web_search=web_search)


async def test_fake_text_llm_answers_deterministically_at_no_cost() -> None:
    llm = FakeTextLLM()

    first, again = await llm.generate(_request()), await llm.generate(_request())

    assert first.text == again.text
    assert first.text != (await llm.generate(_request("Something else"))).text
    receipt = first.receipt
    assert (receipt.cost_usd, receipt.cost_source, receipt.call_id, receipt.cached) == (
        Decimal(0),
        None,
        None,
        False,
    )


async def test_fake_text_llm_records_every_request() -> None:
    llm = FakeTextLLM()

    await llm.generate(_request("one"))
    await llm.generate_structured(_request("two"), Script)

    assert [r.messages[0].content for r in llm.requests] == ["one", "two"]


async def test_fake_text_llm_cites_a_source_when_web_search_is_on() -> None:
    result = await FakeTextLLM().generate(_request(web_search=True))

    assert result.citations
    assert result.citations[0].url.startswith("https://")


@pytest.mark.parametrize("model", ARTIFACTS.values(), ids=ARTIFACTS.keys())
async def test_fake_text_llm_returns_schema_valid_output_for_every_artifact(
    model: type[Artifact],
) -> None:
    result = await FakeTextLLM().generate_structured(_request(), model)

    assert isinstance(result.value, model)
    assert model.model_validate_json(result.value.model_dump_json()) == result.value
    assert result.receipt.cost_usd == Decimal(0)


async def test_fake_text_llm_uses_a_sample_it_was_given() -> None:
    llm = FakeTextLLM(samples={Unknown: Unknown(answer="42")})

    result = await llm.generate_structured(_request(), Unknown)

    assert result.value == Unknown(answer="42")


async def test_fake_text_llm_refuses_a_schema_it_has_no_sample_for() -> None:
    with pytest.raises(FakeProviderError, match="Unknown"):
        await FakeTextLLM().generate_structured(_request(), Unknown)


async def test_fake_critic_passes_gates_by_default() -> None:
    critic = FakeCritic()

    result = await critic.critique(CriticRequest("critic", "Is it good?", "text"), GateResult)

    assert (result.value.passed, result.value.feedback, result.value.escalate) == (True, (), False)
    assert set(result.value.scores.values()) == {1.0}
    assert critic.requests[0].rubric == "Is it good?"


async def test_fake_critic_answers_other_schemas_from_the_samples() -> None:
    result = await FakeCritic().critique(CriticRequest("critic", "Check", "text"), FactCheckReport)

    assert result.value == load_sample(FactCheckReport)


async def test_fake_critic_returns_a_verdict_it_was_given() -> None:
    failing = load_sample(GateResult)
    critic = FakeCritic(samples={GateResult: failing})

    result = await critic.critique(CriticRequest("critic", "rubric", "text"), GateResult)

    assert result.value.passed is False
