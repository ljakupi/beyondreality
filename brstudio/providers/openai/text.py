"""OpenAIText: the TextLLM on OpenAI's Responses API, with structured output and web search.

Read 2026-11-30:
- https://developers.openai.com/api/reference/resources/responses/methods/create
- https://developers.openai.com/api/docs/guides/structured-outputs
- https://developers.openai.com/api/docs/guides/tools-web-search
- https://developers.openai.com/api/docs/pricing

Every call goes through the CallPipeline (cache, budget, ledger) and a RetryingSender (429,
5xx and timeouts, honouring Retry-After). A structured answer is validated with the requested
Pydantic model *inside* the call. An answer that fails validation, a refusal or a cut-short
response raises ModelOutputError: the ledger records the call as failed at its reported cost,
and the answer is never cached, so asking again pays for a fresh one (ADR 0013).
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import httpx
from pydantic import BaseModel, ValidationError

from brstudio.config.models import ModelRegistry, ModelSpec, Provider
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings
from brstudio.contracts.base import validation_problems
from brstudio.errors import ModelOutputError, ProviderResponseError, UnusableModelError
from brstudio.providers.base import StructuredResult, TextRequest, TextResult
from brstudio.providers.calls import CallOutcome, CallReceipt, CallSpec
from brstudio.providers.offline import require_online
from brstudio.providers.openai.costs import actual_usd, estimate_usd, require_text_prices
from brstudio.providers.openai.schema import schema_name, strict_schema
from brstudio.providers.openai.wire import Body, Reply, ResponseBody, request_body, to_reply
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender

API_BASE: Final = "https://api.openai.com/v1"
PROVIDER: Final = Provider.OPENAI
# A cap for requests that set none, well under the models' 128K limit, so a call's budget
# reservation stays modest. A stage that needs more output asks for it.
DEFAULT_MAX_OUTPUT_TOKENS: Final = 32_000
DEFAULT_MAX_WEB_SEARCHES: Final = 5
# Reasoning and web search can take minutes. A shorter read timeout would make the sender retry
# a call OpenAI is still working on (and may bill), so every request sets its own.
DEFAULT_TIMEOUT_S: Final = 600.0
CONNECT_TIMEOUT_S: Final = 10.0

type Check = Callable[[str], tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class OpenAIConfig:
    """Which models exist, where the API is, and the caps for requests that set none."""

    registry: ModelRegistry
    base_url: str = API_BASE
    max_web_searches: int = DEFAULT_MAX_WEB_SEARCHES
    default_max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    timeout_s: float = DEFAULT_TIMEOUT_S


class OpenAIText:
    """A TextLLM backed by OpenAI. Models are registry keys whose provider is `openai`.

    The key is read from the Keychain before every call, cached or not, so that a missing key
    fails before the pipeline reserves budget rather than leaving a failed row.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        secrets: SecretStore,
        pipeline: CallPipeline,
        sender: RetryingSender,
        config: OpenAIConfig,
    ) -> None:
        require_online(settings, "OpenAIText")
        self._secrets = secrets
        self._pipeline = pipeline
        self._sender = sender
        self._config = config
        self._url = f"{config.base_url.rstrip('/')}/responses"
        self._timeout = httpx.Timeout(config.timeout_s, connect=CONNECT_TIMEOUT_S).as_dict()

    async def generate(self, request: TextRequest) -> TextResult:
        """Free text, with the web sources it cited when `request.web_search` is set."""
        reply, receipt = await self._respond(request, None, lambda _text: ())
        return TextResult(reply.text, receipt, reply.citation_list())

    async def generate_structured[T: BaseModel](
        self, request: TextRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """Output in `schema`'s shape, validated with it. Raises ModelOutputError if unusable."""
        reply, receipt = await self._respond(request, _text_format(schema), _validator(schema))
        try:
            value = schema.model_validate_json(reply.text)
        except ValidationError as error:  # only a cache entry from older code can get here
            raise _output_error(tuple(validation_problems(error)), None) from error
        return StructuredResult(value, receipt, reply.citation_list())

    async def _respond(
        self, request: TextRequest, text_format: dict[str, object] | None, check: Check
    ) -> tuple[Reply, CallReceipt]:
        planned = _plan(self._config, request, text_format)
        spec, body = planned.spec, planned.body

        # Read before the pipeline reserves budget, so a missing key leaves no ledger row.
        key = self._secrets.require(SecretName.OPENAI)

        async def send() -> CallOutcome:
            return await self._send(spec, body, key, check)

        result = await self._pipeline.run(planned.call, send)
        try:
            reply = Reply.model_validate(result.response)
        except ValidationError as error:  # a cache entry written by an older adapter
            entry = result.receipt.request_hash
            raise ProviderResponseError(
                f"openai: cache entry {entry} isn't a reply this adapter can read; to ask again, "
                f"delete responses/{entry[:2]}/{entry}.json under the provider cache "
                "(library/_cache)",
                provider=PROVIDER.value,
            ) from error
        return reply, result.receipt

    async def _send(self, spec: ModelSpec, body: Body, key: Secret, check: Check) -> CallOutcome:
        """POST the request; parse, cost and check the answer before the pipeline caches it."""
        response = await self._sender.send(
            httpx.Request(
                "POST",
                self._url,
                json=body,
                headers={"Authorization": f"Bearer {key.reveal()}"},
                extensions={"timeout": self._timeout},
            )
        )
        try:
            parsed = ResponseBody.model_validate_json(response.content)
        except ValidationError as error:
            raise ProviderResponseError(
                f"openai: unexpected response: {'; '.join(validation_problems(error))[:300]}",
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
    """A request as it will be sent: the model, the JSON body and the pipeline's call."""

    spec: ModelSpec
    body: Body
    call: CallSpec


def estimate_cost(
    config: OpenAIConfig, request: TextRequest, schema: type[BaseModel] | None = None
) -> CallSpec:
    """The call OpenAIText would make for `request` (with `schema` for structured output),
    with its estimate and request hash inputs. Pure: no key, no network (a dry run prices with
    it)."""
    text_format = None if schema is None else _text_format(schema)
    return _plan(config, request, text_format).call


def _plan(
    config: OpenAIConfig, request: TextRequest, text_format: dict[str, object] | None
) -> _Planned:
    spec = _model(config, request.model_key)
    body = request_body(
        spec.model_id,
        request,
        max_output_tokens=_max_output_tokens(config, request, spec),
        max_web_searches=config.max_web_searches,
        text_format=text_format,
    )
    call = CallSpec(
        provider=PROVIDER,
        model=spec.model_id,
        params=body,
        estimate_usd=estimate_usd(spec, body),
        production_id=request.production_id,
    )
    return _Planned(spec, body, call)


def _text_format(schema: type[BaseModel]) -> dict[str, object]:
    return {
        "type": "json_schema",
        "name": schema_name(schema),
        "schema": strict_schema(schema),
        "strict": True,
    }


def _model(config: OpenAIConfig, key: str) -> ModelSpec:
    spec = config.registry.get(key)
    if spec.provider is not PROVIDER:
        raise UnusableModelError(f"models.yaml {key!r} is a {spec.provider.value} model")
    require_text_prices(key, spec)
    return spec


def _max_output_tokens(config: OpenAIConfig, request: TextRequest, spec: ModelSpec) -> int:
    wanted = request.max_output_tokens or config.default_max_output_tokens
    limit = spec.limits.max_output_tokens
    return wanted if limit is None else min(wanted, limit)


def _validator(schema: type[BaseModel]) -> Check:
    def check(text: str) -> tuple[str, ...]:
        try:
            schema.model_validate_json(text)
        except ValidationError as error:
            return tuple(validation_problems(error))
        return ()

    return check


def _output_error(problems: tuple[str, ...], cost: Decimal | None) -> ModelOutputError:
    return ModelOutputError(
        f"openai: unusable output: {'; '.join(problems)[:300]}",
        provider=PROVIDER.value,
        problems=problems,
        cost_usd=cost,
    )
