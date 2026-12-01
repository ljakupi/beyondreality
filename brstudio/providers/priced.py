"""Priced fakes: providers that answer like the fakes, but plan each request at its real price.

`priced_providers` wraps a set of providers (the fakes, in a dry run). Every request is first
priced with the real adapter's `estimate_cost` (`Estimators`) and added to a `CallPlan`, then
handed to the wrapped provider for its answer. Pricing a request the real adapter would refuse
(a prompt too long for the model, say) raises the same error the live run would.
"""

from dataclasses import dataclass

from pydantic import BaseModel

from brstudio.providers.base import (
    Aligner,
    AlignRequest,
    AlignResult,
    Critic,
    CriticRequest,
    GeneratedMedia,
    ImageGenerator,
    ImageRequest,
    MusicGenerator,
    Providers,
    SfxGenerator,
    SoundRequest,
    SpeechRequest,
    SpeechSynthesizer,
    StructuredResult,
    TextLLM,
    TextRequest,
    TextResult,
    VideoGenerator,
    VideoRequest,
)
from brstudio.providers.cache import ResponseCache
from brstudio.providers.estimates import CallPlan, Capability, Estimators


@dataclass(frozen=True, slots=True)
class Pricing:
    """Where planned calls go, how they're priced, and the cache that makes a call free."""

    plan: CallPlan
    estimators: Estimators
    cache: ResponseCache


@dataclass(frozen=True, slots=True)
class PricedText:
    """A TextLLM that plans each request as OpenAIText would send it."""

    inner: TextLLM
    pricing: Pricing

    async def generate(self, request: TextRequest) -> TextResult:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.text(request)
        self.pricing.plan.add(Capability.TEXT, spec, self.pricing.cache)
        return await self.inner.generate(request)

    async def generate_structured[T: BaseModel](
        self, request: TextRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """Plan the structured call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.text(request, schema)
        self.pricing.plan.add(Capability.TEXT, spec, self.pricing.cache)
        return await self.inner.generate_structured(request, schema)


@dataclass(frozen=True, slots=True)
class PricedCritic:
    """A Critic that plans each request as AnthropicCritic would send it."""

    inner: Critic
    pricing: Pricing

    async def critique[T: BaseModel](
        self, request: CriticRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.critic(request, schema)
        self.pricing.plan.add(Capability.CRITIC, spec, self.pricing.cache)
        return await self.inner.critique(request, schema)


@dataclass(frozen=True, slots=True)
class PricedSpeech:
    """A SpeechSynthesizer that plans each request as ElevenLabsSpeech would send it."""

    inner: SpeechSynthesizer
    pricing: Pricing

    async def synthesize(self, request: SpeechRequest) -> GeneratedMedia:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.speech(request)
        self.pricing.plan.add(Capability.SPEECH, spec, self.pricing.cache)
        return await self.inner.synthesize(request)


@dataclass(frozen=True, slots=True)
class PricedAligner:
    """An Aligner that plans each request as ElevenLabsAligner would send it."""

    inner: Aligner
    pricing: Pricing

    async def align(self, request: AlignRequest) -> AlignResult:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.aligner(request)
        self.pricing.plan.add(Capability.ALIGNER, spec, self.pricing.cache)
        return await self.inner.align(request)


@dataclass(frozen=True, slots=True)
class PricedMusic:
    """A MusicGenerator that plans each request as ElevenLabsMusic would send it."""

    inner: MusicGenerator
    pricing: Pricing

    async def compose(self, request: SoundRequest) -> GeneratedMedia:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.music(request)
        self.pricing.plan.add(Capability.MUSIC, spec, self.pricing.cache)
        return await self.inner.compose(request)


@dataclass(frozen=True, slots=True)
class PricedSfx:
    """An SfxGenerator that plans each request as ElevenLabsSfx would send it."""

    inner: SfxGenerator
    pricing: Pricing

    async def generate(self, request: SoundRequest) -> GeneratedMedia:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.sfx(request)
        self.pricing.plan.add(Capability.SFX, spec, self.pricing.cache)
        return await self.inner.generate(request)


@dataclass(frozen=True, slots=True)
class PricedImage:
    """An ImageGenerator that plans each request as HiggsfieldImage would send it."""

    inner: ImageGenerator
    pricing: Pricing

    async def generate(self, request: ImageRequest) -> GeneratedMedia:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.image(request)
        self.pricing.plan.add(Capability.IMAGE, spec, self.pricing.cache)
        return await self.inner.generate(request)


@dataclass(frozen=True, slots=True)
class PricedVideo:
    """A VideoGenerator that plans each request as HiggsfieldVideo would send it."""

    inner: VideoGenerator
    pricing: Pricing

    async def generate(self, request: VideoRequest) -> GeneratedMedia:
        """Plan the call, then answer with the wrapped provider."""
        spec = self.pricing.estimators.video(request)
        self.pricing.plan.add(Capability.VIDEO, spec, self.pricing.cache)
        return await self.inner.generate(request)


def priced_providers(providers: Providers, pricing: Pricing) -> Providers:
    """`providers`, each wrapped so its requests are planned and priced in `pricing.plan`."""
    return Providers(
        text=PricedText(providers.text, pricing),
        critic=PricedCritic(providers.critic, pricing),
        speech=PricedSpeech(providers.speech, pricing),
        aligner=PricedAligner(providers.aligner, pricing),
        music=PricedMusic(providers.music, pricing),
        sfx=PricedSfx(providers.sfx, pricing),
        image=PricedImage(providers.image, pricing),
        video=PricedVideo(providers.video, pricing),
    )
