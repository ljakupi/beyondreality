import json
from decimal import Decimal

import pytest

from brstudio.config.models import ModelSpec, PriceUnit
from brstudio.errors import UnusableModelError
from brstudio.providers.base import Message, TextRequest
from brstudio.providers.openai.costs import (
    SEARCH_CONTENT_TOKENS,
    actual_usd,
    estimate_usd,
    require_text_prices,
)
from brstudio.providers.openai.wire import Reply, request_body

PRICES = {
    "input_mtok": "8",
    "cached_input_mtok": "0.40",
    "output_mtok": "40",
    "web_search_call": "0.01",
}


def _spec(**prices: str) -> ModelSpec:
    """A registry entry, parsed the way models.yaml is (as JSON) with these prices."""
    entry = {
        "provider": "openai",
        "model_id": "gpt-x",
        "billing": "metered",
        "prices": prices,
        "priced_at": "2026-11-30",
        "source": "https://example.org/pricing",
    }
    return ModelSpec.model_validate_json(json.dumps(entry))


def _reply(
    *,
    input_tokens: int = 0,
    cached: int = 0,
    output_tokens: int = 0,
    searches: int = 0,
    reported: bool = True,
) -> Reply:
    return Reply(
        response_id="resp_1",
        status="completed",
        incomplete_reason=None,
        text="ok",
        refusal=None,
        citations=(),
        usage_reported=reported,
        input_tokens=input_tokens,
        cached_input_tokens=cached,
        output_tokens=output_tokens,
        web_search_calls=searches,
    )


# --- actual cost, one priced unit at a time ------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        pytest.param(_reply(input_tokens=1_000_000), "8.0000", id="input_mtok"),
        pytest.param(
            _reply(input_tokens=1_000_000, cached=1_000_000), "0.4000", id="cached_input_mtok"
        ),
        pytest.param(_reply(output_tokens=1_000_000), "40.0000", id="output_mtok"),
        pytest.param(_reply(searches=3), "0.0300", id="web_search_call"),
        pytest.param(
            _reply(input_tokens=2_000, cached=1_000, output_tokens=500, searches=1),
            "0.0384",  # 1000*8/M + 1000*0.4/M + 500*40/M + 0.01 = 0.008 + 0.0004 + 0.02 + 0.01
            id="all-units",
        ),
    ],
)
def test_actual_usd_prices_each_reported_unit(reply: Reply, expected: str) -> None:
    assert actual_usd(_spec(**PRICES), reply) == Decimal(expected)


def test_actual_usd_rounds_up_to_a_hundredth_of_a_cent() -> None:
    assert actual_usd(_spec(**PRICES), _reply(input_tokens=1)) == Decimal("0.0001")


def test_actual_usd_charges_cached_tokens_at_the_input_price_when_none_is_listed() -> None:
    spec = _spec(input_mtok="8", output_mtok="40")

    assert actual_usd(spec, _reply(input_tokens=1_000_000, cached=1_000_000)) == Decimal("8.0000")


def test_actual_usd_is_none_when_no_usage_was_reported() -> None:
    assert actual_usd(_spec(**PRICES), _reply(reported=False)) is None


def test_actual_usd_refuses_searches_without_a_search_price() -> None:
    with pytest.raises(UnusableModelError, match="web_search_call"):
        actual_usd(_spec(input_mtok="8", output_mtok="40"), _reply(searches=1))


# --- the estimate -----------------------------------------------------------------------------


def _body(text: str, *, max_output: int = 1_000, web_search: bool = False) -> dict[str, object]:
    request = TextRequest("openai_text", (Message("user", text),), web_search=web_search)
    return request_body("gpt-x", request, max_output_tokens=max_output, max_web_searches=4)


def test_estimate_usd_covers_a_call_that_uses_its_whole_output_cap() -> None:
    text = "Why do Saturn's rings shine? " * 200
    realistic = _reply(input_tokens=len(text) // 4, output_tokens=1_000)

    estimate = estimate_usd(_spec(**PRICES), _body(text))

    actual = actual_usd(_spec(**PRICES), realistic)
    assert actual is not None
    assert estimate >= actual


def test_estimate_usd_adds_each_allowed_search_and_its_content() -> None:
    spec = _spec(**PRICES)

    extra = estimate_usd(spec, _body("q", web_search=True)) - estimate_usd(spec, _body("q"))

    per_search = Decimal("0.01") + Decimal(SEARCH_CONTENT_TOKENS) * 8 / 1_000_000
    tools_json = Decimal(30) * 8 / 1_000_000  # the tools entry itself counts as input
    assert per_search * 4 <= extra <= per_search * 4 + tools_json


def test_require_text_prices_names_what_is_missing() -> None:
    with pytest.raises(UnusableModelError, match="output_mtok"):
        require_text_prices("openai_text", _spec(input_mtok="8"))


def test_price_units_cover_web_search() -> None:
    assert PriceUnit("web_search_call") is PriceUnit.WEB_SEARCH_CALL
