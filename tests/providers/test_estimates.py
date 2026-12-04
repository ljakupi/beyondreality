from decimal import Decimal
from pathlib import Path

import pytest

from brstudio.config.models import Provider
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallSpec
from brstudio.providers.estimates import CallPlan, Capability, PlanLine
from brstudio.providers.request_hash import request_hash


def _spec(model: str = "gpt-x", usd: str = "0.10", prompt: str = "rings") -> CallSpec:
    return CallSpec(
        provider=Provider.OPENAI, model=model, params={"input": prompt}, estimate_usd=Decimal(usd)
    )


@pytest.fixture
def cache(tmp_path: Path) -> ResponseCache:
    return ResponseCache(tmp_path / "_cache")


def test_call_plan_add_plans_an_uncached_call_at_its_estimate(cache: ResponseCache) -> None:
    planned = CallPlan().add(Capability.TEXT, _spec(usd="0.25"), cache)

    assert (planned.cached, planned.cost_usd) == (False, Decimal("0.25"))


def test_call_plan_add_plans_a_cached_call_at_zero(cache: ResponseCache) -> None:
    spec = _spec(usd="0.25")
    key = request_hash(provider=spec.provider, model=spec.model, params=spec.params, inputs={})
    cache.put_json(key, {"text": "an earlier answer"})

    planned = CallPlan().add(Capability.TEXT, spec, cache)

    assert (planned.cached, planned.estimate_usd, planned.cost_usd) == (
        True,
        Decimal("0.25"),
        Decimal(0),
    )


def test_call_plan_total_adds_up_what_each_call_would_cost(cache: ResponseCache) -> None:
    plan = CallPlan()
    plan.add(Capability.TEXT, _spec(usd="0.10", prompt="a"), cache)
    plan.add(Capability.TEXT, _spec(usd="0.0250", prompt="b"), cache)

    assert plan.total_usd == Decimal("0.1250")


def test_call_plan_lines_group_by_provider_and_model_in_first_seen_order(
    cache: ResponseCache,
) -> None:
    plan = CallPlan()
    plan.add(Capability.TEXT, _spec("gpt-b", "0.10", "a"), cache)
    plan.add(Capability.TEXT, _spec("gpt-a", "0.20", "b"), cache)
    plan.add(Capability.TEXT, _spec("gpt-b", "0.30", "c"), cache)

    assert plan.lines() == (
        PlanLine(Provider.OPENAI, "gpt-b", calls=2, cached=0, cost_usd=Decimal("0.40")),
        PlanLine(Provider.OPENAI, "gpt-a", calls=1, cached=0, cost_usd=Decimal("0.20")),
    )


def test_an_empty_call_plan_costs_nothing() -> None:
    assert (CallPlan().total_usd, CallPlan().lines()) == (Decimal(0), ())


def test_call_plan_problems_lists_each_refusal_reason_once() -> None:
    plan = CallPlan()
    plan.refuse(Capability.SPEECH, "voice 'placeholder-primary' is a placeholder")
    plan.refuse(Capability.MUSIC, "too short")
    plan.refuse(Capability.SPEECH, "voice 'placeholder-primary' is a placeholder")

    assert plan.problems() == ("voice 'placeholder-primary' is a placeholder", "too short")
    assert plan.total_usd == Decimal(0)
