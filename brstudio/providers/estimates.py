"""What a run would spend: each planned call priced with the real adapter's `estimate_cost`.

A dry run (`br run --dry-run`, and the estimate a live run shows before it asks) runs the
pipeline on the fakes, but prices every request as the real adapter would send it. The
estimators here need only `models.yaml`: no settings, no key, no HTTP client, so they work
offline. A request whose answer the response cache already holds is planned at $0, because the
pipeline would serve it from the cache.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel

from brstudio.config.models import ModelRegistry, Provider
from brstudio.providers.anthropic import critic as anthropic_critic
from brstudio.providers.anthropic.critic import AnthropicConfig
from brstudio.providers.base import (
    AlignRequest,
    CriticRequest,
    ImageRequest,
    SoundRequest,
    SpeechRequest,
    TextRequest,
    VideoRequest,
)
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallSpec
from brstudio.providers.elevenlabs import aligner as elevenlabs_aligner
from brstudio.providers.elevenlabs import sound as elevenlabs_sound
from brstudio.providers.elevenlabs import speech as elevenlabs_speech
from brstudio.providers.elevenlabs.common import ElevenLabsConfig
from brstudio.providers.higgsfield import image as higgsfield_image
from brstudio.providers.higgsfield import video as higgsfield_video
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.openai import text as openai_text
from brstudio.providers.openai.text import OpenAIConfig
from brstudio.providers.request_hash import request_hash


class Capability(StrEnum):
    """Which provider capability a planned call goes to (the fields of `Providers`)."""

    TEXT = "text"
    CRITIC = "critic"
    SPEECH = "speech"
    ALIGNER = "aligner"
    MUSIC = "music"
    SFX = "sfx"
    IMAGE = "image"
    VIDEO = "video"


@dataclass(frozen=True, slots=True)
class PlannedCall:
    """One request a run would make, and what it would cost. A cached one costs nothing."""

    capability: Capability
    provider: Provider
    model: str
    estimate_usd: Decimal
    cached: bool

    @property
    def cost_usd(self) -> Decimal:
        """What the call would add to the ledger: $0 when the cache holds its answer."""
        return Decimal(0) if self.cached else self.estimate_usd


@dataclass(frozen=True, slots=True)
class PlanLine:
    """The planned calls to one provider and model: how many, how many cached, their cost."""

    provider: Provider
    model: str
    calls: int
    cached: int
    cost_usd: Decimal


@dataclass(frozen=True, slots=True)
class Refusal:
    """A request the real adapter would refuse before sending it, so a live run would stop."""

    capability: Capability
    problem: str


@dataclass(slots=True)
class CallPlan:
    """The calls a dry run planned, in the order they were asked for, and the requests the
    real adapters would refuse (which aren't priced)."""

    calls: list[PlannedCall] = field(default_factory=list)
    refusals: list[Refusal] = field(default_factory=list)

    def refuse(self, capability: Capability, problem: str) -> None:
        """Note a request the real adapter would refuse, with its reason."""
        self.refusals.append(Refusal(capability, problem))

    def problems(self) -> tuple[str, ...]:
        """Each distinct refusal reason once, in the order first met."""
        return tuple(dict.fromkeys(refusal.problem for refusal in self.refusals))

    def add(self, capability: Capability, spec: CallSpec, cache: ResponseCache) -> PlannedCall:
        """Plan `spec`'s call, at $0 if `cache` already holds its answer."""
        key = request_hash(
            provider=spec.provider, model=spec.model, params=spec.params, inputs=spec.inputs
        )
        planned = PlannedCall(
            capability,
            spec.provider,
            spec.model,
            spec.estimate_usd,
            cached=cache.get_json(key) is not None,
        )
        self.calls.append(planned)
        return planned

    @property
    def total_usd(self) -> Decimal:
        """What every planned call would add to the ledger."""
        return sum((call.cost_usd for call in self.calls), Decimal(0))

    def lines(self) -> tuple[PlanLine, ...]:
        """One line per provider and model, in the order each was first planned."""
        grouped: dict[tuple[Provider, str], list[PlannedCall]] = defaultdict(list)
        for call in self.calls:
            grouped[call.provider, call.model].append(call)
        return tuple(
            PlanLine(
                provider,
                model,
                calls=len(calls),
                cached=sum(call.cached for call in calls),
                cost_usd=sum((call.cost_usd for call in calls), Decimal(0)),
            )
            for (provider, model), calls in grouped.items()
        )


class Estimators:
    """Each real adapter's `estimate_cost`, configured from the model registry alone."""

    def __init__(self, registry: ModelRegistry) -> None:
        self._openai = OpenAIConfig(registry=registry)
        self._anthropic = AnthropicConfig(registry=registry)
        self._elevenlabs = ElevenLabsConfig(registry=registry)
        self._higgsfield = HiggsfieldConfig(registry=registry)

    def text(self, request: TextRequest, schema: type[BaseModel] | None = None) -> CallSpec:
        """OpenAIText's call for `request` (structured in `schema`'s shape when given)."""
        return openai_text.estimate_cost(self._openai, request, schema)

    def critic(self, request: CriticRequest, schema: type[BaseModel]) -> CallSpec:
        """AnthropicCritic's call for `request`. Reads the images it names."""
        return anthropic_critic.estimate_cost(self._anthropic, request, schema)

    def speech(self, request: SpeechRequest) -> CallSpec:
        """ElevenLabsSpeech's call for `request`."""
        return elevenlabs_speech.estimate_cost(self._elevenlabs, request)

    def aligner(self, request: AlignRequest) -> CallSpec:
        """ElevenLabsAligner's call for `request`. Reads the audio, whose length prices it."""
        return elevenlabs_aligner.estimate_cost(self._elevenlabs, request)

    def music(self, request: SoundRequest) -> CallSpec:
        """ElevenLabsMusic's call for `request`."""
        return elevenlabs_sound.estimate_music_cost(self._elevenlabs, request)

    def sfx(self, request: SoundRequest) -> CallSpec:
        """ElevenLabsSfx's call for `request`."""
        return elevenlabs_sound.estimate_sfx_cost(self._elevenlabs, request)

    def image(self, request: ImageRequest) -> CallSpec:
        """HiggsfieldImage's call for `request`."""
        return higgsfield_image.estimate_cost(self._higgsfield, request)

    def video(self, request: VideoRequest) -> CallSpec:
        """HiggsfieldVideo's call for `request`. Reads the keyframe, whose hash is an input."""
        return higgsfield_video.estimate_cost(self._higgsfield, request)
