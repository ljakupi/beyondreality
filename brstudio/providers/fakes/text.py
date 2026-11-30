"""Fake language models: deterministic text, and structured output from the contract samples."""

import json
from collections.abc import Mapping

from pydantic import BaseModel

from brstudio.contracts.base import Artifact
from brstudio.contracts.gate import GateResult
from brstudio.contracts.samples import load_sample, sample_path
from brstudio.errors import FakeProviderError
from brstudio.providers.base import (
    Citation,
    CriticRequest,
    StructuredResult,
    TextRequest,
    TextResult,
)
from brstudio.providers.fakes.common import fake_request_hash, free_receipt

type Samples = Mapping[type[BaseModel], BaseModel]


def _sample[T: BaseModel](schema: type[T], samples: Samples) -> T:
    """The given sample for `schema`, else its packaged contract sample."""
    given = samples.get(schema)
    if isinstance(given, schema):
        return given
    if issubclass(schema, Artifact) and sample_path(schema.kind).is_file():
        return load_sample(schema)
    raise FakeProviderError(
        f"the fake has no sample for {schema.__name__}; pass one with samples={{...}} "
        "or add brstudio/contracts/samples/<kind>.json"
    )


class FakeTextLLM:
    """A TextLLM that never calls anything. `samples` overrides the packaged contract samples."""

    def __init__(self, samples: Samples | None = None) -> None:
        self._samples: Samples = dict(samples or {})
        self.requests: list[TextRequest] = []

    async def generate(self, request: TextRequest) -> TextResult:
        """A short text derived from the request, the same every time it's asked."""
        self.requests.append(request)
        key = fake_request_hash(request)
        prompt = request.messages[-1].content[:80]
        citations = (
            (Citation(f"https://example.org/fake-source/{key[:8]}", "Fake source"),)
            if request.web_search
            else ()
        )
        return TextResult(
            f"[fake {request.model_key} {key[:8]}] {prompt}", free_receipt(request), citations
        )

    async def generate_structured[T: BaseModel](
        self, request: TextRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """The sample for `schema`, already valid."""
        self.requests.append(request)
        return StructuredResult(_sample(schema, self._samples), free_receipt(request))


class FakeCritic:
    """A Critic that passes every gate unless given another verdict in `samples`."""

    def __init__(self, samples: Samples | None = None) -> None:
        self._samples: Samples = dict(samples or {})
        self.requests: list[CriticRequest] = []

    async def critique[T: BaseModel](
        self, request: CriticRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """A verdict in `schema`'s shape; a GateResult passes with no feedback by default."""
        self.requests.append(request)
        if schema is GateResult and schema not in self._samples:
            passing = schema.model_validate_json(_passing_gate())
            return StructuredResult(passing, free_receipt(request))
        return StructuredResult(_sample(schema, self._samples), free_receipt(request))


def _passing_gate() -> str:
    """The sample gate result turned into a clean pass (every score 1.0), as JSON."""
    sample = load_sample(GateResult).model_dump(mode="json")
    scores = dict.fromkeys(sample["scores"], 1.0)
    return json.dumps(
        {**sample, "passed": True, "scores": scores, "feedback": [], "escalate": False}
    )
