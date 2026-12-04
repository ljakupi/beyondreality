"""The model registry: which vendor model each registry key means, what it costs and its limits.

Code refers to models only by registry key (CLAUDE.md red line 8); vendor model ids and prices
live in `models.yaml` next to this module. Adapters add their entries from the vendor's current
docs (the /new-provider skill), each with the date it was priced and where.
"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from brstudio.config.yaml_file import read_yaml_as_json
from brstudio.errors import ModelRegistryError, UnknownModelError, YamlFileError

DEFAULT_MODELS_PATH = Path(__file__).with_name("models.yaml")

RegistryKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
ModelId = Annotated[str, StringConstraints(pattern=r"^\S+$")]
RequestFormat = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]


class Provider(StrEnum):
    """Vendors with paid calls. Must match brstudio.db.models.enums.ProviderName (a test checks)."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    ELEVENLABS = "elevenlabs"
    HIGGSFIELD = "higgsfield"


class Billing(StrEnum):
    """How a model is paid for.

    metered: each call costs its price.
    subscription: covered by a monthly plan; the ledger records the price as a notional cost.
    """

    METERED = "metered"
    SUBSCRIPTION = "subscription"


class PriceUnit(StrEnum):
    """What one price is per, in USD."""

    INPUT_MTOK = "input_mtok"  # a million input tokens
    CACHED_INPUT_MTOK = "cached_input_mtok"  # a million cached input tokens (cache reads)
    CACHE_WRITE_MTOK = "cache_write_mtok"  # a million input tokens written to a prompt cache
    OUTPUT_MTOK = "output_mtok"  # a million output tokens
    VIDEO_SECOND = "video_second"  # a second of generated video
    AUDIO_SECOND = "audio_second"  # a second of generated or transcribed audio
    IMAGE = "image"  # one generated image
    KCHAR = "kchar"  # a thousand characters of input text
    REQUEST = "request"  # one call
    WEB_SEARCH_CALL = "web_search_call"  # one hosted web search an LLM ran


class _Config(BaseModel):
    """Strict, closed and frozen, like the contracts, so a typo in the file is an error."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Limits(_Config):
    """What a model accepts. Unset limits are not checked."""

    min_clip_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    max_clip_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    max_output_tokens: int | None = Field(default=None, gt=0)
    max_chars: int | None = Field(default=None, gt=0)
    max_images: int | None = Field(default=None, gt=0)  # images one request may carry
    max_image_tokens: int | None = Field(default=None, gt=0)  # the most tokens one image costs
    # The voice speeds a speech model applies. A speech model without them ignores speed, so a
    # request for any speed but 1.0 is refused rather than silently spoken at 1.0 (#121).
    min_speed: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    max_speed: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _min_below_max(self) -> Self:
        if (
            self.min_clip_s is not None
            and self.max_clip_s is not None
            and self.min_clip_s >= self.max_clip_s
        ):
            raise ValueError("min_clip_s must be below max_clip_s")
        if (self.min_speed is None) != (self.max_speed is None):
            raise ValueError("set min_speed and max_speed together, or neither")
        if (
            self.min_speed is not None
            and self.max_speed is not None
            and self.min_speed >= self.max_speed
        ):
            raise ValueError("min_speed must be below max_speed")
        return self

    def speed_problem(self, speed: float) -> str | None:
        """Why a model can't speak at `speed`, or None. 1.0 (the voice's default) always works."""
        if speed == 1.0:
            return None
        if self.min_speed is None or self.max_speed is None:
            return (
                f"it doesn't apply voice speed, so it can't speak at {speed}; use a speech model "
                "with min_speed and max_speed in models.yaml"
            )
        if not self.min_speed <= speed <= self.max_speed:
            return f"it speaks at {self.min_speed}-{self.max_speed}, not {speed}"
        return None


class ModelSpec(_Config):
    """One registry entry."""

    provider: Provider
    model_id: ModelId
    # The request body the adapter builds, for a vendor whose models each take their own
    # (Higgsfield, ADR 0027). The adapter names the formats it speaks and refuses any other.
    request_format: RequestFormat | None = None
    billing: Billing
    prices: Mapping[PriceUnit, Annotated[Decimal, Field(ge=0)]] = Field(min_length=1)
    limits: Limits = Field(default_factory=Limits)
    priced_at: date
    source: HttpUrl

    @field_validator("prices", mode="after")
    @classmethod
    def _read_only(cls, value: Mapping[PriceUnit, Decimal]) -> Mapping[PriceUnit, Decimal]:
        return MappingProxyType(dict(value))


class ProviderLimits(_Config):
    """What a vendor account allows across all its models."""

    # Calls in flight at once, for every model of the provider together (the plan's limit).
    max_concurrent: int = Field(ge=1, le=64)


class ModelRegistry(_Config):
    """Every model the app may call, by registry key, and each provider's account limits."""

    models: Mapping[RegistryKey, ModelSpec]
    providers: Mapping[Provider, ProviderLimits] = Field(default_factory=dict)

    @field_validator("models", mode="after")
    @classmethod
    def _read_only(cls, value: Mapping[str, ModelSpec]) -> Mapping[str, ModelSpec]:
        return MappingProxyType(dict(sorted(value.items())))

    @field_validator("providers", mode="after")
    @classmethod
    def _providers_read_only(
        cls, value: Mapping[Provider, ProviderLimits]
    ) -> Mapping[Provider, ProviderLimits]:
        return MappingProxyType(dict(value))

    def max_concurrent(self, provider: Provider) -> int:
        """How many of `provider`'s calls may run at once: its limit, or 1 when none is set."""
        limits = self.providers.get(provider)
        return limits.max_concurrent if limits is not None else 1

    def keys(self) -> tuple[str, ...]:
        """The registry keys, sorted."""
        return tuple(self.models)

    def get(self, key: str) -> ModelSpec:
        """The entry for `key`, or UnknownModelError naming the keys that exist."""
        try:
            return self.models[key]
        except KeyError:
            raise UnknownModelError(key, self.keys()) from None


def load_models(path: Path = DEFAULT_MODELS_PATH) -> ModelRegistry:
    """Parse and validate the registry, raising ModelRegistryError with every problem found."""
    try:
        text = read_yaml_as_json(path)
    except YamlFileError as error:
        raise ModelRegistryError(path, (error.problem,)) from error
    try:
        return ModelRegistry.model_validate_json(text)
    except ValidationError as error:
        raise ModelRegistryError(path, tuple(_problems(error))) from error


def _problems(error: ValidationError) -> list[str]:
    """One `where: what` line per problem."""
    return [
        f"{'.'.join(str(part) for part in problem['loc']) or '(whole file)'}: "
        f"{problem['msg'].removeprefix('Value error, ')}"
        for problem in error.errors(include_url=False)
    ]
