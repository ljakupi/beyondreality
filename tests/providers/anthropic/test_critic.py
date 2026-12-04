import base64
import json
import random
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from vcr.errors import CannotOverwriteExistingCassetteException

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.contracts.gate import GateResult
from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import (
    BudgetExceededError,
    MissingSecretError,
    ModelOutputError,
    ProviderRequestError,
    ProviderResponseError,
    UnusableInputError,
    UnusableModelError,
)
from brstudio.providers.anthropic.critic import (
    CONNECT_TIMEOUT_S,
    DEFAULT_TIMEOUT_S,
    NON_STREAMING_MAX_TOKENS,
    AnthropicConfig,
    AnthropicCritic,
    estimate_cost,
)
from brstudio.providers.base import CriticRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender, RetryPolicy
from tests.fakes.call_ledger import InMemoryCallLedger, Row
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring
from tests.providers.cassettes import cassette_vcr

PRODUCTION = 3
TEST_KEY = "sk-ant-test-not-a-real-key"
VCR = cassette_vcr("anthropic")
# The 1x1 PNG the image cassette was written with.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
TEXT_RUBRIC = (
    "You grade documentary narration for factual accuracy and clarity. Score accuracy and "
    "clarity from 0 to 1. Pass only if both are at least 0.7. When it fails, give feedback "
    "that names the problem and the fix."
)
TEXT_SUBJECT = "Narration: Saturn's rings are made of solid rock and are millions of years old."
IMAGE_RUBRIC = (
    "You grade a documentary keyframe against its shot description. Score match and sharpness "
    "from 0 to 1. Pass only if both are at least 0.7."
)
IMAGE_SUBJECT = "Shot sh04: Saturn's rings seen edge-on from Cassini, sharp, no on-screen text."

_CRITIC = {
    "provider": "anthropic",
    "model_id": "claude-opus-5-5",
    "billing": "metered",
    "prices": {
        "input_mtok": "4.00",
        "cached_input_mtok": "0.20",
        "cache_write_mtok": "5.00",
        "output_mtok": "20.00",
    },
    "limits": {"max_output_tokens": 128000, "max_images": 600, "max_image_tokens": 4784},
    "priced_at": "2026-11-30",
    "source": "https://platform.claude.com/docs/en/about-claude/pricing",
}
REGISTRY = ModelRegistry.model_validate_json(
    json.dumps(
        {
            "models": {
                "anthropic_critic": _CRITIC,
                "critic_without_image_limits": {**_CRITIC, "limits": {}},
                "critic_with_a_small_cap": {**_CRITIC, "limits": {"max_output_tokens": 1000}},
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
PASSING = {
    "schema_version": "1.0",
    "passed": True,
    "scores": [{"key": "accuracy", "value": 0.9}],
    "feedback": [],
    "escalate": False,
}


class Harness:
    """An AnthropicCritic on an in-memory ledger, a temp cache and a fake clock."""

    def __init__(self, tmp_path: Path, keyring: InMemoryKeyring, *, budget: str = "20") -> None:
        self.clock = FakeClock()
        self.ledger = InMemoryCallLedger(budgets={PRODUCTION: Decimal(budget)})
        self.cache = ResponseCache(tmp_path / "_cache")
        self.secrets = SecretStore(keyring)
        self.secrets.store(SecretName.ANTHROPIC, Secret(TEST_KEY))
        self.pipeline = CallPipeline(cache=self.cache, ledger=self.ledger, clock=self.clock)
        self.frame = tmp_path / "frame.png"
        self.frame.write_bytes(PNG)

    def adapter(self, transport: httpx.AsyncBaseTransport | None = None) -> AnthropicCritic:
        sender = RetryingSender(
            httpx.AsyncClient(transport=transport),
            provider=Provider.ANTHROPIC,
            clock=self.clock,
            policy=RetryPolicy(max_attempts=3),
            rng=random.Random(1),
        )
        return AnthropicCritic(
            settings=Settings(offline=False, _env_file=None),
            secrets=self.secrets,
            pipeline=self.pipeline,
            sender=sender,
            config=AnthropicConfig(registry=REGISTRY),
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


def _text_request(subject: str = TEXT_SUBJECT, **extra: Any) -> CriticRequest:
    extra.setdefault("max_output_tokens", 2000)
    extra.setdefault("model_key", "anthropic_critic")
    return CriticRequest(rubric=TEXT_RUBRIC, subject=subject, production_id=PRODUCTION, **extra)


def _image_request(frame: Path) -> CriticRequest:
    return CriticRequest(
        "anthropic_critic",
        IMAGE_RUBRIC,
        IMAGE_SUBJECT,
        images=(frame,),
        production_id=PRODUCTION,
        max_output_tokens=2000,
    )


def _ok(
    verdict: object = PASSING, *, stop_reason: str = "end_turn", **extra: Any
) -> httpx.Response:
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": json.dumps(verdict)}],
        "stop_reason": stop_reason,
        "stop_details": None,
        "usage": {"input_tokens": 100, "output_tokens": 50},
        **extra,
    }
    return httpx.Response(200, json=body)


def cache_is_empty(cache: ResponseCache) -> bool:
    return not any((cache.root / "responses").rglob("*.json"))


# --- request mapping and response parsing (cassettes) -------------------------------------


async def test_critique_returns_the_verdict_with_its_scores_as_a_mapping(harness: Harness) -> None:
    with VCR.use_cassette("critique_text.json"):
        result = await harness.adapter().critique(_text_request(), GateResult)

    gate = result.value
    assert (gate.passed, dict(gate.scores), gate.escalate) == (
        False,
        {"accuracy": 0.2, "clarity": 0.9},
        False,
    )
    assert gate.feedback[0].startswith("The rings are mostly water ice")


async def test_critique_records_the_cost_from_reported_usage(harness: Harness) -> None:
    with VCR.use_cassette("critique_text.json"):
        result = await harness.adapter().critique(_text_request(), GateResult)

    # 412 input tokens at $4/M and 286 output at $20/M = $0.007368, rounded up
    expected = Decimal("0.0074")
    row = harness.only_row()
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.SUCCEEDED,
        expected,
        CostSource.REPORTED,
    )
    assert (result.receipt.cost_usd, result.receipt.cost_source) == (expected, CostSource.REPORTED)


async def test_critique_sends_images_and_scores_them(harness: Harness) -> None:
    with VCR.use_cassette("critique_image.json"):
        result = await harness.adapter().critique(_image_request(harness.frame), GateResult)

    assert (result.value.passed, dict(result.value.scores)) == (
        True,
        {"match": 0.92, "sharpness": 0.88},
    )
    # 1240 input tokens (the image included) at $4/M and 198 output at $20/M = $0.00892
    assert result.receipt.cost_usd == Decimal("0.0090")


async def test_a_request_the_cassette_does_not_hold_fails_instead_of_reaching_the_network(
    harness: Harness,
) -> None:
    unknown = pytest.raises(CannotOverwriteExistingCassetteException)

    with VCR.use_cassette("critique_text.json"), unknown:
        await harness.adapter().critique(_text_request("Narration: a different line."), GateResult)


async def test_critique_authenticates_with_the_key_and_the_api_version(harness: Harness) -> None:
    vendor = Vendor(_ok())

    await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    [sent] = vendor.requests
    assert (str(sent.url), sent.headers["x-api-key"], sent.headers["anthropic-version"]) == (
        "https://api.anthropic.com/v1/messages",
        TEST_KEY,
        "2026-10-21",
    )
    assert "authorization" not in sent.headers


async def test_critique_clamps_the_output_cap_to_what_one_request_can_finish(
    harness: Harness,
) -> None:
    vendor = Vendor(_ok())

    await harness.adapter(vendor.transport()).critique(
        _text_request(max_output_tokens=500_000), GateResult
    )

    assert json.loads(vendor.requests[0].content)["max_tokens"] == NON_STREAMING_MAX_TOKENS


async def test_critique_clamps_the_output_cap_to_a_lower_model_limit(harness: Harness) -> None:
    vendor = Vendor(_ok())

    await harness.adapter(vendor.transport()).critique(
        _text_request(max_output_tokens=500_000, model_key="critic_with_a_small_cap"), GateResult
    )

    assert json.loads(vendor.requests[0].content)["max_tokens"] == 1000


async def test_each_request_carries_the_configured_read_timeout(harness: Harness) -> None:
    vendor = Vendor(_ok())

    await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    timeout = vendor.requests[0].extensions["timeout"]
    assert (timeout["read"], timeout["connect"]) == (DEFAULT_TIMEOUT_S, CONNECT_TIMEOUT_S)


# --- unusable output -----------------------------------------------------------------------


async def test_invalid_output_raises_with_the_problems(harness: Harness) -> None:
    with VCR.use_cassette("critique_invalid.json"), pytest.raises(ModelOutputError) as caught:
        await harness.adapter().critique(_text_request(), GateResult)

    assert caught.value.retryable
    assert any("a passed gate can't escalate" in p for p in caught.value.problems)


async def test_invalid_output_is_charged_and_never_cached(harness: Harness) -> None:
    with VCR.use_cassette("critique_invalid.json"), pytest.raises(ModelOutputError):
        await harness.adapter().critique(_text_request(), GateResult)

    row = harness.only_row()
    # 412 input tokens at $4/M and 301 output at $20/M = $0.007668, rounded up
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.FAILED,
        Decimal("0.0077"),
        CostSource.REPORTED,
    )
    assert cache_is_empty(harness.cache)


async def test_a_key_given_twice_is_unusable_output(harness: Harness) -> None:
    twice = {**PASSING, "scores": [{"key": "a", "value": 1}, {"key": "a", "value": 0}]}
    vendor = Vendor(_ok(twice))

    with pytest.raises(ModelOutputError, match="appears more than once"):
        await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)


async def test_a_refusal_raises_model_output_error(harness: Harness) -> None:
    details = {"type": "refusal", "category": "cyber", "explanation": "Declined."}
    vendor = Vendor(_ok({}, stop_reason="refusal", stop_details=details))

    with pytest.raises(ModelOutputError, match=r"refused \(cyber\)"):
        await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)


async def test_a_cut_short_answer_raises_model_output_error(harness: Harness) -> None:
    vendor = Vendor(_ok({"passed": True}, stop_reason="max_tokens"))

    with pytest.raises(ModelOutputError, match="cut short"):
        await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)


async def test_an_unreadable_response_keeps_the_estimate(harness: Harness) -> None:
    vendor = Vendor(httpx.Response(200, json={"unexpected": True}))

    with pytest.raises(ProviderResponseError, match="unexpected response"):
        await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    row = harness.only_row()
    assert (row.status, row.cost_source) == (ProviderCallStatus.FAILED, CostSource.ESTIMATE)
    assert row.cost_usd > 0


async def test_a_cached_answer_that_fails_the_schema_raises_without_a_call(
    harness: Harness,
) -> None:
    first = await harness.adapter(Vendor(_ok()).transport()).critique(_text_request(), GateResult)
    key = first.receipt.request_hash
    stale = harness.cache.get_json(key)
    assert isinstance(stale, dict)
    harness.cache.put_json(key, {**stale, "text": '{"passed": true}'})
    vendor = Vendor()

    with pytest.raises(ModelOutputError, match="scores") as caught:
        await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    assert (caught.value.cost_usd, vendor.requests) == (None, [])


# --- cache and budget come before any HTTP call --------------------------------------------


async def test_a_cache_hit_makes_no_http_call(harness: Harness) -> None:
    vendor = Vendor(_ok())
    adapter = harness.adapter(vendor.transport())

    first = await adapter.critique(_text_request(), GateResult)
    second = await adapter.critique(_text_request(), GateResult)

    assert (second.value, second.receipt.cached, second.receipt.cost_usd) == (
        first.value,
        True,
        Decimal(0),
    )
    assert (len(vendor.requests), len(harness.ledger.rows)) == (1, 1)


async def test_a_changed_image_is_a_new_request(harness: Harness, tmp_path: Path) -> None:
    vendor = Vendor(_ok(), _ok())
    adapter = harness.adapter(vendor.transport())
    other = tmp_path / "other.png"
    other.write_bytes(PNG + b"\0")

    first = await adapter.critique(_image_request(harness.frame), GateResult)
    second = await adapter.critique(_image_request(other), GateResult)

    assert first.receipt.request_hash != second.receipt.request_hash
    assert (len(vendor.requests), second.receipt.cached) == (2, False)


async def test_the_budget_check_blocks_before_any_http_call(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring, budget="0.01")
    vendor = Vendor(_ok())

    with pytest.raises(BudgetExceededError):
        await harness.adapter(vendor.transport()).critique(
            _text_request(max_output_tokens=16_000), GateResult
        )

    assert (vendor.requests, harness.ledger.rows) == ([], {})


async def test_a_missing_key_fails_before_any_reservation(
    tmp_path: Path, fake_keyring: InMemoryKeyring
) -> None:
    harness = Harness(tmp_path, fake_keyring)
    fake_keyring.passwords.clear()
    vendor = Vendor(_ok())

    with pytest.raises(MissingSecretError, match="br secrets set anthropic"):
        await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    assert (vendor.requests, harness.ledger.rows) == ([], {})


async def test_an_unreadable_image_fails_before_any_reservation(
    harness: Harness, tmp_path: Path
) -> None:
    bmp = tmp_path / "frame.bmp"
    bmp.write_bytes(b"BM" + b"\0" * 32)
    vendor = Vendor(_ok())

    with pytest.raises(UnusableInputError, match=r"frame\.bmp"):
        await harness.adapter(vendor.transport()).critique(_image_request(bmp), GateResult)

    assert (vendor.requests, harness.ledger.rows) == ([], {})


# --- retries ---------------------------------------------------------------------------------


async def test_a_429_is_retried_after_its_retry_after(harness: Harness) -> None:
    vendor = Vendor(httpx.Response(429, headers={"retry-after": "2"}), _ok())

    result = await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    assert (result.value.passed, len(vendor.requests), harness.clock.sleeps) == (True, 2, [2.0])
    assert len(harness.ledger.rows) == 1


async def test_an_overloaded_529_is_retried_with_backoff(harness: Harness) -> None:
    overloaded = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    vendor = Vendor(httpx.Response(529, json=overloaded), httpx.Response(500), _ok())

    result = await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    assert (result.value.passed, len(vendor.requests), len(harness.clock.sleeps)) == (True, 3, 2)


async def test_a_400_is_not_retried_and_costs_nothing(harness: Harness) -> None:
    error = {
        "type": "error",
        "error": {"type": "invalid_request_error", "message": "output_config: invalid schema"},
    }
    vendor = Vendor(httpx.Response(400, json=error))

    with pytest.raises(ProviderRequestError, match="invalid schema"):
        await harness.adapter(vendor.transport()).critique(_text_request(), GateResult)

    row = harness.only_row()
    assert (len(vendor.requests), row.status, row.cost_usd) == (
        1,
        ProviderCallStatus.FAILED,
        Decimal(0),
    )


# --- models ----------------------------------------------------------------------------------


async def test_a_model_from_another_provider_is_refused(harness: Harness) -> None:
    vendor = Vendor(_ok())

    with pytest.raises(UnusableModelError, match="openai"):
        await harness.adapter(vendor.transport()).critique(
            _text_request(model_key="openai_text"), GateResult
        )

    assert vendor.requests == []


async def test_images_for_a_model_without_image_limits_are_refused(harness: Harness) -> None:
    request = CriticRequest(
        "critic_without_image_limits", IMAGE_RUBRIC, IMAGE_SUBJECT, images=(harness.frame,)
    )

    with pytest.raises(UnusableModelError, match="max_images"):
        await harness.adapter(Vendor().transport()).critique(request, GateResult)


async def test_estimate_cost_is_the_call_the_adapter_reserves(harness: Harness) -> None:
    request = _text_request()

    with VCR.use_cassette("critique_text.json"):
        await harness.adapter().critique(request, GateResult)

    assert estimate_cost(AnthropicConfig(registry=REGISTRY), request, GateResult) == (
        harness.only_row().spec
    )


async def test_estimate_cost_with_images_is_the_call_the_adapter_reserves(harness: Harness) -> None:
    request = _image_request(harness.frame)

    with VCR.use_cassette("critique_image.json"):
        await harness.adapter().critique(request, GateResult)

    spec = estimate_cost(AnthropicConfig(registry=REGISTRY), request, GateResult)
    assert spec == harness.only_row().spec
    assert spec.inputs
