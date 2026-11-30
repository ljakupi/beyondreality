import json
from decimal import ROUND_UP, Decimal
from typing import Any

import pytest

from brstudio.config.models import ModelSpec
from brstudio.errors import UnusableModelError
from brstudio.providers.anthropic.costs import (
    BYTES_PER_TOKEN,
    FORMAT_PROMPT_TOKENS,
    actual_usd,
    estimate_usd,
    require_prices,
)
from brstudio.providers.anthropic.wire import Reply

PRICES = {
    "input_mtok": "4.00",
    "cached_input_mtok": "0.20",
    "cache_write_mtok": "5.00",
    "output_mtok": "20.00",
}


def _spec(prices: dict[str, str] = PRICES, **limits: int) -> ModelSpec:
    return ModelSpec.model_validate_json(
        json.dumps(
            {
                "provider": "anthropic",
                "model_id": "claude-test",
                "billing": "metered",
                "prices": prices,
                "limits": limits,
                "priced_at": "2026-11-30",
                "source": "https://example.org/pricing",
            }
        )
    )


def _reply(**usage: Any) -> Reply:
    counts = {
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "output_tokens": 0,
    }
    return Reply(
        message_id="msg_1",
        model="claude-test",
        stop_reason="end_turn",
        refusal_category=None,
        refusal_explanation=None,
        text="{}",
        usage_reported=True,
        **{**counts, **usage},
    )


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        ({"input_tokens": 1_000_000}, Decimal("4.0000")),
        ({"cache_read_tokens": 1_000_000}, Decimal("0.2000")),
        ({"cache_write_tokens": 1_000_000}, Decimal("5.0000")),
        ({"output_tokens": 1_000_000}, Decimal("20.0000")),
    ],
)
def test_actual_usd_prices_each_reported_unit(usage: dict[str, int], expected: Decimal) -> None:
    assert actual_usd(_spec(), _reply(**usage)) == expected


def test_actual_usd_adds_the_units_and_rounds_up_to_the_ledger_unit() -> None:
    # 1200 input at $4/M + 300 cache read at $0.20/M + 450 output at $20/M = $0.01386
    reply = _reply(input_tokens=1200, cache_read_tokens=300, output_tokens=450)

    assert actual_usd(_spec(), reply) == Decimal("0.0139")


def test_actual_usd_is_none_without_reported_usage() -> None:
    reply = _reply().model_copy(update={"usage_reported": False})

    assert actual_usd(_spec(), reply) is None


def _body(max_tokens: int = 1000, *, text: str = "x" * 300) -> dict[str, object]:
    return {
        "model": "claude-test",
        "max_tokens": max_tokens,
        "system": "rubric",
        "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
        "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": {}}},
    }


def test_estimate_usd_counts_the_prompt_the_format_prompt_and_the_whole_output_cap() -> None:
    body = _body()
    prompt = {k: body[k] for k in ("system", "messages", "output_config")}
    prompt_bytes = len(json.dumps(prompt, separators=(",", ":"), sort_keys=True).encode())
    input_tokens = -(-prompt_bytes // BYTES_PER_TOKEN) + FORMAT_PROMPT_TOKENS
    expected = Decimal(input_tokens) * Decimal("4") / 10**6 + Decimal(1000) * Decimal("20") / 10**6

    assert estimate_usd(_spec(), body, image_count=0) == expected.quantize(
        Decimal("0.0001"), ROUND_UP
    )


def test_estimate_usd_counts_each_image_at_its_most() -> None:
    spec = _spec(max_image_tokens=5000)

    with_images = estimate_usd(spec, _body(), image_count=2)

    # two images at 5000 tokens each, at $4/M
    assert with_images - estimate_usd(spec, _body(), image_count=0) == Decimal("0.0400")


def test_estimate_usd_covers_what_a_call_can_be_charged() -> None:
    text = "The rings are mostly water ice. " * 20
    body = _body(max_tokens=2000, text=text)
    # A generous real count: a token per three bytes of text, all uncached, the whole cap spent.
    real_input = len(text.encode()) // 3 + FORMAT_PROMPT_TOKENS
    charged = actual_usd(_spec(), _reply(input_tokens=real_input, output_tokens=2000))

    assert charged is not None
    assert estimate_usd(_spec(), body, image_count=0) >= charged


def test_estimate_usd_refuses_images_without_a_per_image_limit() -> None:
    with pytest.raises(UnusableModelError, match="max_image_tokens"):
        estimate_usd(_spec(), _body(), image_count=1)


def test_require_prices_names_each_missing_price() -> None:
    prices = {"input_mtok": "4", "output_mtok": "20"}

    with pytest.raises(UnusableModelError, match="cached_input_mtok, cache_write_mtok"):
        require_prices("critic", _spec(prices))
