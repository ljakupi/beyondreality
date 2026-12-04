"""AnthropicCritic: the Critic on Anthropic's Messages API, with structured output and images.

Read 2026-11-30:
- https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- https://platform.claude.com/docs/en/build-with-claude/vision
- https://platform.claude.com/docs/en/about-claude/pricing
- https://platform.claude.com/docs/en/api/errors

Red line 6: generation runs on OpenAI and Higgsfield, so a Claude critic never grades its own
work, and a CriticRequest carries only the rubric and the work, never the generator's reasoning.
The rubric is the system prompt; the user turn holds the images, then the text to grade. The
adapter adds no prompt text of its own.

Every call goes through the CallPipeline (cache, budget, ledger) and a RetryingSender (429,
5xx including 529 "overloaded", and timeouts, honouring Retry-After). The answer is decoded and
validated with the requested Pydantic model *inside* the call. An answer that fails validation,
a refusal or a cut-short answer raises ModelOutputError: the ledger records the call as failed
at its reported cost, and the answer is never cached (ADR 0013). A refusal isn't re-run on
another model (no server-side fallbacks, ADR 0014): the stage retries or escalates.
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

import httpx
from pydantic import BaseModel, ValidationError

from brstudio.config.models import ModelRegistry, ModelSpec, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.contracts.base import validation_problems
from brstudio.errors import ModelOutputError, ProviderResponseError, UnusableModelError
from brstudio.providers.anthropic.costs import actual_usd, estimate_usd, require_prices
from brstudio.providers.anthropic.schema import OutputSchema, output_schema
from brstudio.providers.anthropic.wire import (
    API_VERSION,
    Body,
    Image,
    MessageBody,
    Reply,
    Shape,
    load_images,
    request_body,
    to_reply,
    with_image_data,
)
from brstudio.providers.base import CriticRequest, StructuredResult
from brstudio.providers.calls import CallOutcome, CallReceipt, CallSpec
from brstudio.providers.offline import require_online
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender

API_BASE: Final = "https://api.anthropic.com/v1"
PROVIDER: Final = Provider.ANTHROPIC
# A cap for requests that set none. Thinking counts against it, so it leaves room for both.
DEFAULT_MAX_OUTPUT_TOKENS: Final = 16_000
# The most output one non-streaming request asks for, whatever the caller wants. Anthropic's
# SDKs refuse non-streaming requests expected to run past 10 minutes, reckoning an hour for
# 128K tokens; this stays under that, so an answer finishes inside the read timeout. A call
# that timed out would be retried and could be billed for each attempt.
NON_STREAMING_MAX_TOKENS: Final = 21_000
# Claude Opus 5.5 defaults to medium; it's set explicitly so a changed default can't move costs.
DEFAULT_EFFORT: Final = "medium"

type Effort = Literal["low", "medium", "high", "xhigh", "max"]

# A shorter read timeout would make the sender retry a call Anthropic is still working on (and
# may bill), so every request sets its own.
DEFAULT_TIMEOUT_S: Final = 600.0
CONNECT_TIMEOUT_S: Final = 10.0

type Check = Callable[[str], tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class AnthropicConfig:
    """Which models exist, where the API is, and the defaults for requests that set none."""

    registry: ModelRegistry
    base_url: str = API_BASE
    default_max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    effort: Effort = DEFAULT_EFFORT
    timeout_s: float = DEFAULT_TIMEOUT_S


class AnthropicCritic:
    """A Critic backed by Anthropic. Models are registry keys whose provider is `anthropic`.

    Images are read and checked, and the key is read from the Keychain, before the pipeline
    reserves budget, so a bad image or a missing key leaves no ledger row.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        secrets: SecretStore,
        pipeline: CallPipeline,
        sender: RetryingSender,
        config: AnthropicConfig,
    ) -> None:
        require_online(settings, "AnthropicCritic")
        self._secrets = secrets
        self._pipeline = pipeline
        self._sender = sender
        self._config = config
        self._url = f"{config.base_url.rstrip('/')}/messages"
        self._timeout = httpx.Timeout(config.timeout_s, connect=CONNECT_TIMEOUT_S).as_dict()

    async def critique[T: BaseModel](
        self, request: CriticRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """A verdict in `schema`'s shape, validated with it. Raises ModelOutputError if unusable."""
        planned = _plan(self._config, request, schema)
        spec, body, images = planned.spec, planned.body, planned.images
        key = self._secrets.require(SecretName.ANTHROPIC)
        output = planned.output
        check = _validator(output, schema)

        async def send() -> CallOutcome:
            return await self._send(spec, with_image_data(body, images), key, check)

        result = await self._pipeline.run(planned.call, send)
        reply = _cached_reply(result.response, result.receipt)
        try:
            value = schema.model_validate_json(output.decode(reply.text))
        except (ValueError, ValidationError) as error:  # only a cache entry from older code
            raise _output_error(_problems(error), None) from error
        return StructuredResult(value, result.receipt)

    async def _send(self, spec: ModelSpec, body: Body, key: Secret, check: Check) -> CallOutcome:
        """POST the request; parse, cost and check the answer before the pipeline caches it."""
        response = await self._sender.send(
            httpx.Request(
                "POST",
                self._url,
                json=body,
                headers={"x-api-key": key.reveal(), "anthropic-version": API_VERSION},
                extensions={"timeout": self._timeout},
            )
        )
        try:
            parsed = MessageBody.model_validate_json(response.content)
        except ValidationError as error:
            raise ProviderResponseError(
                f"anthropic: unexpected response: {'; '.join(validation_problems(error))[:300]}",
                provider=PROVIDER.value,
            ) from error
        reply = to_reply(parsed)
        cost = actual_usd(spec, reply)
        problems = reply.problems() or check(reply.text)
        if problems:
            raise _output_error(problems, cost)
        return CallOutcome(reply.model_dump(mode="json"), cost)


@dataclass(frozen=True, slots=True)
class _Planned:
    """A critique as it will be sent: the model, output schema, images, body and call."""

    spec: ModelSpec
    output: OutputSchema
    images: tuple[Image, ...]
    body: Body
    call: CallSpec


def estimate_cost(
    config: AnthropicConfig, request: CriticRequest, schema: type[BaseModel]
) -> CallSpec:
    """The call AnthropicCritic would make for `request`, with its estimate. It reads the
    images (their hashes are inputs) but needs no key and no network (a dry run prices with
    it)."""
    return _plan(config, request, schema).call


def _plan(config: AnthropicConfig, request: CriticRequest, schema: type[BaseModel]) -> _Planned:
    spec = _model(config, request.model_key)
    output = output_schema(schema)
    images = load_images(request.images, max_images=_max_images(spec, request))
    shape = Shape(spec.model_id, _max_tokens(config, request, spec), config.effort, output.schema)
    body = request_body(request, shape, images)
    call = CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=body,
        estimate_usd=estimate_usd(spec, body, image_count=len(images)),
        production_id=request.production_id,
        inputs={image.role: image.sha256 for image in images},
    )
    return _Planned(spec, output, images, body, call)


def _model(config: AnthropicConfig, key: str) -> ModelSpec:
    spec = config.registry.get(key)
    if spec.provider is not PROVIDER:
        raise UnusableModelError(f"models.yaml {key!r} is a {spec.provider.value} model")
    require_prices(key, spec)
    return spec


def _max_tokens(config: AnthropicConfig, request: CriticRequest, spec: ModelSpec) -> int:
    wanted = request.max_output_tokens or config.default_max_output_tokens
    limit = spec.limits.max_output_tokens or NON_STREAMING_MAX_TOKENS
    return min(wanted, limit, NON_STREAMING_MAX_TOKENS)


def _max_images(spec: ModelSpec, request: CriticRequest) -> int:
    """How many images the model takes; refuses images for a model with no such limit."""
    limit = spec.limits.max_images
    if limit is None:
        if request.images:
            raise UnusableModelError(f"{spec.model_id} has no max_images limit in models.yaml")
        return 0
    return limit


def _cached_reply(response: object, receipt: CallReceipt) -> Reply:
    try:
        return Reply.model_validate(response)
    except ValidationError as error:  # a cache entry written by an older adapter
        entry = receipt.request_hash
        raise ProviderResponseError(
            f"anthropic: cache entry {entry} isn't a reply this adapter can read; to ask again, "
            f"delete responses/{entry[:2]}/{entry}.json under the provider cache "
            "(library/_cache)",
            provider=PROVIDER.value,
        ) from error


def _validator(output: OutputSchema, schema: type[BaseModel]) -> Check:
    def check(text: str) -> tuple[str, ...]:
        try:
            schema.model_validate_json(output.decode(text))
        except (ValueError, ValidationError) as error:
            return _problems(error)
        return ()

    return check


def _problems(error: ValueError) -> tuple[str, ...]:
    """What was wrong with an answer: each validation problem, or the decoding problem."""
    if isinstance(error, ValidationError):
        return tuple(validation_problems(error))
    return (str(error),)


def _output_error(problems: tuple[str, ...], cost: Decimal | None) -> ModelOutputError:
    return ModelOutputError(
        f"anthropic: unusable output: {'; '.join(problems)[:300]}",
        provider=PROVIDER.value,
        problems=problems,
        cost_usd=cost,
    )
