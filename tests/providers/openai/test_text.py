import json
import random
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, Field
from vcr.errors import CannotOverwriteExistingCassetteException

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import (
    BudgetExceededError,
    MissingSecretError,
    ModelOutputError,
    ProviderRequestError,
    ProviderResponseError,
    UnusableModelError,
)
from brstudio.providers.base import Citation, Message, TextRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.openai.text import (
    CONNECT_TIMEOUT_S,
    DEFAULT_TIMEOUT_S,
    OpenAIConfig,
    OpenAIText,
    estimate_cost,
)
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender, RetryPolicy
from tests.fakes.call_ledger import InMemoryCallLedger, Row
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.cassettes import cassette_vcr

PRODUCTION = 3
TEST_KEY = "sk-test-not-a-real-key"
SYSTEM = Message("system", "You are a careful science writer.")
VCR = cassette_vcr("openai")

REGISTRY = ModelRegistry.model_validate_json(
    json.dumps(
        {
            "models": {
                "openai_text": {
                    "provider": "openai",
                    "model_id": "gpt-6.2-astra",
                    "billing": "metered",
                    "prices": {
                        "input_mtok": "8.00",
                        "cached_input_mtok": "0.40",
                        "output_mtok": "40.00",
                        "web_search_call": "0.01",
                    },
                    "limits": {"max_output_tokens": 128000},
                    "priced_at": "2026-11-30",
                    "source": "https://developers.openai.com/api/docs/pricing",
                },
                "critic": {
                    "provider": "anthropic",
                    "model_id": "claude-x",
                    "billing": "metered",
                    "prices": {"input_mtok": "3", "output_mtok": "15"},
                    "priced_at": "2026-11-30",
                    "source": "https://example.org/pricing",
                },
            }
        }
    )
)


class RingFacts(BaseModel):
    """Facts about a planet's rings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    planet: str = Field(description="The planet the rings belong to.")
    ring_count: int = Field(ge=0, description="How many main rings it has.")


class Harness:
    """An OpenAIText on an in-memory ledger, a temp cache and a fake clock."""

    def __init__(self, tmp_path: Path, keyring: InMemoryKeyring, *, budget: str = "20") -> None:
        self.clock = FakeClock()
        self.ledger = InMemoryCallLedger(budgets={PRODUCTION: Decimal(budget)})
        self.cache = ResponseCache(tmp_path / "_cache")
        self.secrets = SecretStore(keyring)
        self.secrets.store(SecretName.OPENAI, Secret(TEST_KEY))
        self.pipeline = CallPipeline(cache=self.cache, ledger=self.ledger, clock=self.clock)

    def adapter(self, transport: httpx.AsyncBaseTransport | None = None) -> OpenAIText:
        client = httpx.AsyncClient(transport=transport)
        sender = RetryingSender(
            client,
            provider=Provider.OPENAI,
            clock=self.clock,
            policy=RetryPolicy(max_attempts=3),
            rng=random.Random(1),
        )
        return OpenAIText(
            settings=Settings(offline=False, _env_file=None),
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=sender,
            config=OpenAIConfig(registry=REGISTRY),
        )

    def only_row(self) -> Row:
        [row] = self.ledger.rows.values()
        return row


class Vendor:
    """A MockTransport handler answering each request with the next scripted response."""

    def __init__(self, *answers: httpx.Response) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answers.pop(0)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


@pytest.fixture
def harness(tmp_path: Path, fake_keyring: InMemoryKeyring) -> Harness:
    return Harness(tmp_path, fake_keyring)


@pytest.fixture
def plain_cassette() -> Iterator[None]:
    with VCR.use_cassette("text_plain.json"):
        yield


def _request(
    text: str = "In one sentence, why do Saturn's rings shine?",
    *,
    model_key: str = "openai_text",
    web_search: bool = False,
    max_output_tokens: int | None = None,
) -> TextRequest:
    return TextRequest(
        model_key=model_key,
        messages=(SYSTEM, Message("user", text)),
        production_id=PRODUCTION,
        web_search=web_search,
        max_output_tokens=max_output_tokens,
    )


def _ok(text: str = "Ice reflects sunlight.", **extra: Any) -> httpx.Response:
    body = {
        "id": "resp_1",
        "object": "response",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "usage": {"input_tokens": 100, "output_tokens": 50},
        **extra,
    }
    return httpx.Response(200, json=body)


def _sent_json(request: httpx.Request) -> Any:
    return json.loads(request.content)


# --- request mapping and response parsing (cassettes) -------------------------------------


@pytest.mark.usefixtures("plain_cassette")
async def test_generate_maps_the_request_and_parses_the_reply(harness: Harness) -> None:
    result = await harness.adapter().generate(_request())

    assert result.text.startswith("Saturn's rings shine because they are made mostly of water ice")
    assert result.citations == ()


@pytest.mark.usefixtures("plain_cassette")
async def test_generate_records_the_cost_from_reported_usage(harness: Harness) -> None:
    result = await harness.adapter().generate(_request())

    # 31 input tokens at $8/M and 58 output tokens at $40/M = $0.002568, rounded up
    expected = Decimal("0.0026")
    row = harness.only_row()
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.SUCCEEDED,
        expected,
        CostSource.REPORTED,
    )
    assert (result.receipt.cost_usd, result.receipt.cost_source) == (expected, CostSource.REPORTED)


async def test_generate_with_web_search_returns_each_citation_once(harness: Harness) -> None:
    request = _request("What did Cassini find in Saturn's rings? Cite sources.", web_search=True)

    with VCR.use_cassette("text_web_search.json"):
        result = await harness.adapter().generate(request)

    assert result.citations == (
        Citation(
            "https://science.nasa.gov/mission/cassini/science/rings/",
            "Cassini: Rings - NASA Science",
        ),
        Citation(
            "https://www.esa.int/Science_Exploration/Space_Science/Cassini-Huygens",
            "Cassini-Huygens - ESA",
        ),
    )


async def test_generate_with_web_search_pays_for_each_search(harness: Harness) -> None:
    request = _request("What did Cassini find in Saturn's rings? Cite sources.", web_search=True)

    with VCR.use_cassette("text_web_search.json"):
        result = await harness.adapter().generate(request)

    # 8388 uncached input at $8/M, 1024 cached at $0.40/M, 812 output at $40/M, 2 searches at $0.01
    # = 0.067104 + 0.0004096 + 0.03248 + 0.02 = 0.1199936, rounded up
    assert result.receipt.cost_usd == Decimal("0.1200")


async def test_generate_structured_returns_the_validated_model(harness: Harness) -> None:
    request = _request("State the facts about Saturn's rings.", max_output_tokens=2000)

    with VCR.use_cassette("structured.json"):
        result = await harness.adapter().generate_structured(request, RingFacts)

    assert result.value == RingFacts(planet="Saturn", ring_count=7)
    assert harness.only_row().status is ProviderCallStatus.SUCCEEDED


async def test_generate_sends_the_key_as_a_bearer_token(harness: Harness) -> None:
    vendor = Vendor(_ok())

    await harness.adapter(vendor.transport()).generate(_request())

    [sent] = vendor.requests
    assert sent.headers["Authorization"] == f"Bearer {TEST_KEY}"
    assert str(sent.url) == "https://api.openai.com/v1/responses"


async def test_generate_clamps_the_output_cap_to_the_model_limit(harness: Harness) -> None:
    vendor = Vendor(_ok())

    await harness.adapter(vendor.transport()).generate(_request(max_output_tokens=500_000))

    assert _sent_json(vendor.requests[0])["max_output_tokens"] == 128000


# --- unusable output -----------------------------------------------------------------------


async def test_invalid_structured_output_raises_with_the_problems(harness: Harness) -> None:
    request = _request("State the facts about Saturn's rings.", max_output_tokens=2000)

    with VCR.use_cassette("structured_invalid.json"), pytest.raises(ModelOutputError) as caught:
        await harness.adapter().generate_structured(request, RingFacts)

    assert caught.value.retryable
    assert any(problem.startswith("ring_count") for problem in caught.value.problems)


async def test_invalid_structured_output_is_charged_and_never_cached(harness: Harness) -> None:
    request = _request("State the facts about Saturn's rings.", max_output_tokens=2000)

    with VCR.use_cassette("structured_invalid.json"), pytest.raises(ModelOutputError):
        await harness.adapter().generate_structured(request, RingFacts)

    row = harness.only_row()
    # 96 input tokens at $8/M and 140 output at $40/M = $0.006368, rounded up
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.FAILED,
        Decimal("0.0064"),
        CostSource.REPORTED,
    )
    assert cache_is_empty(harness.cache)


async def test_a_refusal_raises_model_output_error(harness: Harness) -> None:
    refusal = {"type": "refusal", "refusal": "I can't help with that."}
    vendor = Vendor(_ok(output=[{"type": "message", "role": "assistant", "content": [refusal]}]))

    with pytest.raises(ModelOutputError, match="refused"):
        await harness.adapter(vendor.transport()).generate_structured(_request(), RingFacts)


async def test_a_cut_short_answer_raises_model_output_error(harness: Harness) -> None:
    vendor = Vendor(
        _ok(
            '{"planet": "Sat',
            status="incomplete",
            incomplete_details={"reason": "max_output_tokens"},
        )
    )

    with pytest.raises(ModelOutputError, match="max_output_tokens"):
        await harness.adapter(vendor.transport()).generate(_request())


async def test_an_unreadable_response_keeps_the_estimate(harness: Harness) -> None:
    vendor = Vendor(httpx.Response(200, json={"unexpected": True}))

    with pytest.raises(ProviderResponseError, match="unexpected response"):
        await harness.adapter(vendor.transport()).generate(_request())

    row = harness.only_row()
    assert (row.status, row.cost_source) == (ProviderCallStatus.FAILED, CostSource.ESTIMATE)
    assert row.cost_usd > 0


# --- cache and budget come before any HTTP call --------------------------------------------


async def test_a_cache_hit_makes_no_http_call(harness: Harness) -> None:
    vendor = Vendor(_ok("first"))
    adapter = harness.adapter(vendor.transport())

    first = await adapter.generate(_request())
    second = await adapter.generate(_request())

    assert (second.text, second.receipt.cached, second.receipt.cost_usd) == (
        "first",
        True,
        Decimal(0),
    )
    assert (len(vendor.requests), len(harness.ledger.rows)) == (1, 1)
    assert first.receipt.request_hash == second.receipt.request_hash


async def test_the_budget_check_blocks_before_any_http_call(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.01")
    vendor = Vendor(_ok())

    with pytest.raises(BudgetExceededError):
        await harness.adapter(vendor.transport()).generate(_request())

    assert (vendor.requests, harness.ledger.rows) == ([], {})


async def test_a_missing_key_fails_before_any_reservation(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring)
    fake_keyring.passwords.clear()
    vendor = Vendor(_ok())

    with pytest.raises(MissingSecretError, match="br secrets set openai"):
        await harness.adapter(vendor.transport()).generate(_request())

    assert (vendor.requests, harness.ledger.rows) == ([], {})


# --- retries ---------------------------------------------------------------------------------


async def test_a_429_is_retried_after_its_retry_after(harness: Harness) -> None:
    vendor = Vendor(httpx.Response(429, headers={"Retry-After": "2"}), _ok())

    result = await harness.adapter(vendor.transport()).generate(_request())

    assert (result.text, len(vendor.requests), harness.clock.sleeps) == (
        "Ice reflects sunlight.",
        2,
        [2.0],
    )
    assert len(harness.ledger.rows) == 1


async def test_a_5xx_is_retried_with_backoff(harness: Harness) -> None:
    vendor = Vendor(httpx.Response(503), httpx.Response(500), _ok())

    result = await harness.adapter(vendor.transport()).generate(_request())

    assert (result.text, len(vendor.requests), len(harness.clock.sleeps)) == (
        "Ice reflects sunlight.",
        3,
        2,
    )


async def test_a_400_is_not_retried_and_costs_nothing(harness: Harness) -> None:
    error = {"error": {"message": "Invalid schema", "type": "invalid_request_error"}}
    vendor = Vendor(httpx.Response(400, json=error))

    with pytest.raises(ProviderRequestError, match="Invalid schema"):
        await harness.adapter(vendor.transport()).generate(_request())

    row = harness.only_row()
    assert (len(vendor.requests), row.status, row.cost_usd) == (
        1,
        ProviderCallStatus.FAILED,
        Decimal(0),
    )


# --- models ----------------------------------------------------------------------------------


async def test_a_model_from_another_provider_is_refused(harness: Harness) -> None:
    vendor = Vendor(_ok())

    with pytest.raises(UnusableModelError, match="anthropic"):
        await harness.adapter(vendor.transport()).generate(_request(model_key="critic"))

    assert vendor.requests == []


def cache_is_empty(cache: ResponseCache) -> bool:
    return not any((cache.root / "responses").rglob("*.json"))


async def test_a_request_the_cassette_does_not_hold_fails_instead_of_reaching_the_network(
    harness: Harness,
) -> None:
    unknown = pytest.raises(CannotOverwriteExistingCassetteException)

    with VCR.use_cassette("text_plain.json"), unknown:
        await harness.adapter().generate(_request("A different question?"))


# --- timeouts and stale cache entries ----------------------------------------------------


async def test_each_request_carries_the_configured_read_timeout(harness: Harness) -> None:
    vendor = Vendor(_ok())

    await harness.adapter(vendor.transport()).generate(_request())

    timeout = vendor.requests[0].extensions["timeout"]
    assert (timeout["read"], timeout["connect"]) == (DEFAULT_TIMEOUT_S, CONNECT_TIMEOUT_S)


async def _seed_cache(harness: Harness, request: TextRequest, schema: type[BaseModel]) -> str:
    """Run one call so its request hash is known, then return that hash."""
    vendor = Vendor(_ok('{"planet": "Saturn", "ring_count": 7}'))
    result = await harness.adapter(vendor.transport()).generate_structured(request, schema)
    return result.receipt.request_hash


async def test_a_cached_answer_that_fails_the_schema_raises_without_a_call(
    harness: Harness,
) -> None:
    key = await _seed_cache(harness, _request(), RingFacts)
    stale = harness.cache.get_json(key)
    assert isinstance(stale, dict)
    harness.cache.put_json(key, {**stale, "text": '{"planet": "Saturn"}'})
    vendor = Vendor()

    with pytest.raises(ModelOutputError, match="ring_count") as caught:
        await harness.adapter(vendor.transport()).generate_structured(_request(), RingFacts)

    assert (caught.value.cost_usd, vendor.requests) == (None, [])


async def test_a_cache_entry_of_another_shape_raises_a_typed_error(harness: Harness) -> None:
    key = await _seed_cache(harness, _request(), RingFacts)
    harness.cache.put_json(key, {"answer": "from an older adapter"})

    with pytest.raises(ProviderResponseError, match=key):
        await harness.adapter(Vendor().transport()).generate_structured(_request(), RingFacts)


async def test_estimate_cost_is_the_call_the_adapter_reserves(harness: Harness) -> None:
    request = _request("State the facts about Saturn's rings.", max_output_tokens=2000)

    with VCR.use_cassette("structured.json"):
        await harness.adapter().generate_structured(request, RingFacts)

    assert estimate_cost(OpenAIConfig(registry=REGISTRY), request, RingFacts) == (
        harness.only_row().spec
    )
