"""What an OpenAI text call costs: an upper-bound estimate before it, the reported cost after.

Read 2026-11-30: https://developers.openai.com/api/docs/pricing
- Tokens are priced per million: input, cached input and output (output includes reasoning).
- A hosted web search costs a fee per call, and the search content it reads is billed as input
  tokens at the model's rate (already inside the reported `input_tokens`).

The estimate is what the budget check reserves, so it errs high: every input byte counts as a
third of a token (real text runs nearer four bytes per token), the whole output cap is assumed
used, and each allowed search is assumed to run and read SEARCH_CONTENT_TOKENS of content.
"""

import math
from decimal import ROUND_UP, Decimal

from brstudio.config.models import ModelSpec, PriceUnit
from brstudio.errors import UnusableModelError
from brstudio.hashing import canonical_json
from brstudio.providers.ledger import CENT_HUNDREDTH
from brstudio.providers.openai.wire import Body, Reply

MILLION = Decimal(1_000_000)
BYTES_PER_TOKEN = 3  # deliberately low, so the estimate overcounts input tokens
# Search content read per web search, for the estimate only. The guide caps a search's context
# window at 128K tokens; in practice a search reads far less. Reported usage replaces this.
SEARCH_CONTENT_TOKENS = 16_000

_REQUIRED = (PriceUnit.INPUT_MTOK, PriceUnit.OUTPUT_MTOK)


def require_text_prices(key: str, spec: ModelSpec) -> None:
    """Refuse a registry entry that can't price a text call."""
    missing = [unit.value for unit in _REQUIRED if unit not in spec.prices]
    if missing:
        raise UnusableModelError(f"models.yaml {key!r} has no price for {', '.join(missing)}")


def estimate_usd(spec: ModelSpec, body: Body) -> Decimal:
    """The most the request in `body` should cost, from its size and caps."""
    input_tokens = math.ceil(len(canonical_json(_prompt(body)).encode()) / BYTES_PER_TOKEN)
    output_tokens = _int(body["max_output_tokens"])
    searches = _int(body.get("max_tool_calls", 0)) if "tools" in body else 0
    tokens = (
        _per_token(spec, PriceUnit.INPUT_MTOK) * (input_tokens + searches * SEARCH_CONTENT_TOKENS)
        + _per_token(spec, PriceUnit.OUTPUT_MTOK) * output_tokens
    )
    return _money(tokens + _search_fee(spec, searches))


def actual_usd(spec: ModelSpec, reply: Reply) -> Decimal | None:
    """What the call cost from the usage OpenAI reported, or None when it reported none."""
    if not reply.usage_reported:
        return None
    cached_price = spec.prices.get(PriceUnit.CACHED_INPUT_MTOK, spec.prices[PriceUnit.INPUT_MTOK])
    uncached = reply.input_tokens - reply.cached_input_tokens
    tokens = (
        _per_token(spec, PriceUnit.INPUT_MTOK) * uncached
        + cached_price / MILLION * reply.cached_input_tokens
        + _per_token(spec, PriceUnit.OUTPUT_MTOK) * reply.output_tokens
    )
    return _money(tokens + _search_fee(spec, reply.web_search_calls))


def _prompt(body: Body) -> object:
    """What OpenAI counts as input: the messages, tools and output format."""
    return {key: body[key] for key in ("input", "tools", "text") if key in body}


def _search_fee(spec: ModelSpec, searches: int) -> Decimal:
    if searches == 0:
        return Decimal(0)
    price = spec.prices.get(PriceUnit.WEB_SEARCH_CALL)
    if price is None:
        raise UnusableModelError(f"{spec.model_id} has no web_search_call price in models.yaml")
    return price * searches


def _per_token(spec: ModelSpec, unit: PriceUnit) -> Decimal:
    return spec.prices[unit] / MILLION


def _int(value: object) -> int:
    if not isinstance(value, int):
        raise TypeError(f"expected an int in the request body, got {value!r}")
    return value


def _money(amount: Decimal) -> Decimal:
    """Rounded up to the ledger's $0.0001, so a cost is never under-counted."""
    return amount.quantize(CENT_HUNDREDTH, rounding=ROUND_UP)
