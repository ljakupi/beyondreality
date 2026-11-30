"""What an Anthropic critique costs: an upper-bound estimate before it, the reported cost after.

Read 2026-11-30:
- https://platform.claude.com/docs/en/about-claude/pricing
- https://platform.claude.com/docs/en/build-with-claude/vision (image tokens)

Tokens are priced per million: uncached input, cache reads, cache writes and output. Thinking is
billed as output. `usage.input_tokens` excludes cache reads and writes, which are reported apart.
An image costs ceil(w/28) x ceil(h/28) tokens, capped per model (`max_image_tokens`).

The estimate is what the budget check reserves, so it errs high: every prompt byte counts as a
third of a token (real text runs nearer four bytes per token), each image counts at the model's
cap, structured output's own format prompt counts at FORMAT_PROMPT_TOKENS, and the whole output
cap is assumed used. The adapter sends no `cache_control`, so nothing is priced as a cache write
up front; reported usage covers any that happen.
"""

import math
from decimal import ROUND_UP, Decimal

from brstudio.config.models import ModelSpec, PriceUnit
from brstudio.errors import UnusableModelError
from brstudio.hashing import canonical_json
from brstudio.providers.anthropic.wire import Body, Reply
from brstudio.providers.ledger import CENT_HUNDREDTH

MILLION = Decimal(1_000_000)
BYTES_PER_TOKEN = 3  # deliberately low, so the estimate overcounts input tokens
# Structured output adds a system prompt describing the format. Its size isn't documented;
# this allowance is generous, and reported usage replaces it.
FORMAT_PROMPT_TOKENS = 1_000

_REQUIRED = (
    PriceUnit.INPUT_MTOK,
    PriceUnit.CACHED_INPUT_MTOK,
    PriceUnit.CACHE_WRITE_MTOK,
    PriceUnit.OUTPUT_MTOK,
)
_PROMPT_KEYS = ("system", "messages", "output_config")


def require_prices(key: str, spec: ModelSpec) -> None:
    """Refuse a registry entry that can't price every unit Anthropic reports."""
    missing = [unit.value for unit in _REQUIRED if unit not in spec.prices]
    if missing:
        raise UnusableModelError(f"models.yaml {key!r} has no price for {', '.join(missing)}")


def estimate_usd(spec: ModelSpec, body: Body, *, image_count: int) -> Decimal:
    """The most the request in `body`, carrying `image_count` images, should cost."""
    prompt = {key: body[key] for key in _PROMPT_KEYS if key in body}
    input_tokens = math.ceil(len(canonical_json(prompt).encode()) / BYTES_PER_TOKEN)
    input_tokens += FORMAT_PROMPT_TOKENS + image_count * _image_tokens(spec, image_count)
    output_tokens = _int(body["max_tokens"])
    return _money(
        _per_token(spec, PriceUnit.INPUT_MTOK) * input_tokens
        + _per_token(spec, PriceUnit.OUTPUT_MTOK) * output_tokens
    )


def actual_usd(spec: ModelSpec, reply: Reply) -> Decimal | None:
    """What the call cost from the usage Anthropic reported, or None when it reported none."""
    if not reply.usage_reported:
        return None
    return _money(
        _per_token(spec, PriceUnit.INPUT_MTOK) * reply.input_tokens
        + _per_token(spec, PriceUnit.CACHED_INPUT_MTOK) * reply.cache_read_tokens
        + _per_token(spec, PriceUnit.CACHE_WRITE_MTOK) * reply.cache_write_tokens
        + _per_token(spec, PriceUnit.OUTPUT_MTOK) * reply.output_tokens
    )


def _image_tokens(spec: ModelSpec, image_count: int) -> int:
    limit = spec.limits.max_image_tokens
    if image_count and limit is None:
        raise UnusableModelError(f"{spec.model_id} has no max_image_tokens limit in models.yaml")
    return limit or 0


def _per_token(spec: ModelSpec, unit: PriceUnit) -> Decimal:
    return spec.prices[unit] / MILLION


def _int(value: object) -> int:
    if not isinstance(value, int):
        raise TypeError(f"expected an int in the request body, got {value!r}")
    return value


def _money(amount: Decimal) -> Decimal:
    """Rounded up to the ledger's $0.0001, so a cost is never under-counted."""
    return amount.quantize(CENT_HUNDREDTH, rounding=ROUND_UP)
