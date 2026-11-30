"""The values that flow through the call pipeline: what to call, what came back, what it cost."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from brstudio.config.models import Provider
from brstudio.db.models import CostSource


@dataclass(frozen=True, slots=True)
class CallSpec:
    """One provider request, as an adapter describes it to the pipeline.

    `model` is the vendor model id from the registry, `params` the JSON sent, and `inputs` each
    input file's role and SHA-256; together they make the request hash. `estimate_usd` is what
    the budget check reserves before the call starts.
    """

    provider: Provider
    model: str
    params: Mapping[str, object]
    estimate_usd: Decimal
    production_id: int | None = None
    inputs: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not (self.estimate_usd.is_finite() and self.estimate_usd >= 0):
            raise ValueError(f"estimate_usd must be a non-negative amount, got {self.estimate_usd}")


@dataclass(frozen=True, slots=True)
class CallOutcome:
    """What a finished call returned.

    `response` is the JSON the cache keeps (media goes in the blob store, referenced by hash).
    `cost_usd` is the cost the provider reported, or None to record the estimate.
    """

    response: object
    cost_usd: Decimal | None = None


@dataclass(frozen=True, slots=True)
class CallReceipt:
    """How a call was paid for, without its response: what capability results carry."""

    request_hash: str
    cached: bool
    cost_usd: Decimal
    cost_source: CostSource | None
    call_id: int | None


@dataclass(frozen=True, slots=True)
class CallResult:
    """What the pipeline hands back: the response and how it was paid for.

    A cache hit costs nothing and has no ledger row, so `call_id` and `cost_source` are None.
    """

    response: object
    request_hash: str
    cached: bool
    cost_usd: Decimal
    cost_source: CostSource | None
    call_id: int | None

    @property
    def receipt(self) -> CallReceipt:
        """The cost side of this result."""
        return CallReceipt(
            self.request_hash, self.cached, self.cost_usd, self.cost_source, self.call_id
        )
