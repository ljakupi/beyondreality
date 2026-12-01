"""Which providers a run gets: the fakes in offline mode, the real adapters otherwise.

Offline mode (BR_OFFLINE=1 or `br --offline`) never constructs a real adapter, and every real
adapter calls `offline.require_online()` in its constructor, so one can't be built by accident
either. Adapters never import this module; it imports them.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from typing import Final

import httpx

from brstudio.config.models import ModelRegistry, Provider, load_models
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.errors import ProviderUnavailableError
from brstudio.logging import get_logger
from brstudio.providers.anthropic.critic import AnthropicConfig, AnthropicCritic
from brstudio.providers.base import (
    Aligner,
    Critic,
    ImageGenerator,
    MusicGenerator,
    Providers,
    SfxGenerator,
    SpeechSynthesizer,
    TextLLM,
    VideoGenerator,
)
from brstudio.providers.cache import ResponseCache
from brstudio.providers.call_ledger import CallLedger
from brstudio.providers.clock import Clock, SystemClock
from brstudio.providers.elevenlabs.aligner import ElevenLabsAligner
from brstudio.providers.elevenlabs.common import RETRY_POLICY as ELEVENLABS_RETRY_POLICY
from brstudio.providers.elevenlabs.common import ElevenLabsConfig
from brstudio.providers.elevenlabs.sound import ElevenLabsMusic, ElevenLabsSfx
from brstudio.providers.elevenlabs.speech import ElevenLabsSpeech
from brstudio.providers.fakes import fake_providers
from brstudio.providers.higgsfield.common import HiggsfieldConfig
from brstudio.providers.higgsfield.image import HiggsfieldImage
from brstudio.providers.higgsfield.video import HiggsfieldVideo
from brstudio.providers.openai.text import OpenAIConfig, OpenAIText
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.retry import RetryingSender, RetryPolicy

CACHE_DIR = "_cache"
# Vendors that don't use the default retry policy (each policy's comment says why).
RETRY_POLICIES: Final[Mapping[Provider, RetryPolicy]] = {
    Provider.ELEVENLABS: ELEVENLABS_RETRY_POLICY
}


@dataclass(frozen=True, slots=True)
class Services:
    """What the real adapters of one run share. The caller owns them and closes `http`."""

    ledger: CallLedger
    http: httpx.AsyncClient
    secrets: SecretStore
    clock: Clock = field(default_factory=SystemClock)


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """What a real adapter's factory is given to build it."""

    settings: Settings
    cache: ResponseCache
    services: Services
    registry: ModelRegistry

    def pipeline(self) -> CallPipeline:
        """A call pipeline on this run's cache, ledger and clock."""
        return CallPipeline(
            cache=self.cache, ledger=self.services.ledger, clock=self.services.clock
        )

    def sender(self, provider: Provider) -> RetryingSender:
        """A retrying sender for `provider` on the shared HTTP client, with its retry policy."""
        return RetryingSender(
            self.services.http,
            provider=provider,
            clock=self.services.clock,
            policy=RETRY_POLICIES.get(provider),
        )


type Factory[T] = Callable[[ProviderContext], T]


@dataclass(frozen=True, slots=True)
class RealAdapters:
    """A factory per capability for the real adapters (#16-#20). A test can leave one out."""

    text: Factory[TextLLM] | None = None
    critic: Factory[Critic] | None = None
    speech: Factory[SpeechSynthesizer] | None = None
    aligner: Factory[Aligner] | None = None
    music: Factory[MusicGenerator] | None = None
    sfx: Factory[SfxGenerator] | None = None
    image: Factory[ImageGenerator] | None = None
    video: Factory[VideoGenerator] | None = None


def openai_text(context: ProviderContext) -> OpenAIText:
    """The OpenAI TextLLM (#16)."""
    return OpenAIText(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.OPENAI),
        config=OpenAIConfig(registry=context.registry),
    )


def anthropic_critic(context: ProviderContext) -> AnthropicCritic:
    """The Anthropic Critic (#17)."""
    return AnthropicCritic(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.ANTHROPIC),
        config=AnthropicConfig(registry=context.registry),
    )


def elevenlabs_speech(context: ProviderContext) -> ElevenLabsSpeech:
    """The ElevenLabs SpeechSynthesizer (#18). Its audio goes into the run's blob cache."""
    return ElevenLabsSpeech(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.ELEVENLABS),
        cache=context.cache,
        config=ElevenLabsConfig(registry=context.registry),
    )


def elevenlabs_aligner(context: ProviderContext) -> ElevenLabsAligner:
    """The ElevenLabs Aligner (#18)."""
    return ElevenLabsAligner(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.ELEVENLABS),
        config=ElevenLabsConfig(registry=context.registry),
    )


def elevenlabs_music(context: ProviderContext) -> ElevenLabsMusic:
    """The ElevenLabs MusicGenerator (#19). Its audio goes into the run's blob cache."""
    return ElevenLabsMusic(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.ELEVENLABS),
        cache=context.cache,
        config=ElevenLabsConfig(registry=context.registry),
    )


def elevenlabs_sfx(context: ProviderContext) -> ElevenLabsSfx:
    """The ElevenLabs SfxGenerator (#19). Its audio goes into the run's blob cache."""
    return ElevenLabsSfx(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.ELEVENLABS),
        cache=context.cache,
        config=ElevenLabsConfig(registry=context.registry),
    )


def higgsfield_image(context: ProviderContext) -> HiggsfieldImage:
    """The Higgsfield ImageGenerator (#20). Its stills go into the run's blob cache."""
    return HiggsfieldImage(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.HIGGSFIELD),
        cache=context.cache,
        config=HiggsfieldConfig(registry=context.registry),
    )


def higgsfield_video(context: ProviderContext) -> HiggsfieldVideo:
    """The Higgsfield VideoGenerator (#20). Its clips go into the run's blob cache."""
    return HiggsfieldVideo(
        settings=context.settings,
        secrets=context.services.secrets,
        pipeline=context.pipeline(),
        sender=context.sender(Provider.HIGGSFIELD),
        cache=context.cache,
        config=HiggsfieldConfig(registry=context.registry),
    )


# A real adapter for every capability, so online runs can build all of them.
REAL_ADAPTERS = RealAdapters(
    text=openai_text,
    critic=anthropic_critic,
    speech=elevenlabs_speech,
    aligner=elevenlabs_aligner,
    music=elevenlabs_music,
    sfx=elevenlabs_sfx,
    image=higgsfield_image,
    video=higgsfield_video,
)


def build_providers(
    settings: Settings,
    *,
    services: Services | None = None,
    registry: ModelRegistry | None = None,
    real: RealAdapters = REAL_ADAPTERS,
) -> Providers:
    """The providers for a run, with media cached under `<library_root>/_cache`.

    Online, the real adapters need `services`; `registry` defaults to the shipped models.yaml.
    """
    cache = ResponseCache(settings.library_root / CACHE_DIR)
    if settings.offline:
        get_logger().info("providers.offline", cache=str(cache.root))
        return fake_providers(cache).providers()
    missing = [f.name for f in fields(real) if getattr(real, f.name) is None]
    if missing:
        raise ProviderUnavailableError(
            f"no real adapter for: {', '.join(missing)}; run with --offline instead"
        )
    if services is None:
        raise ProviderUnavailableError(
            "real providers need the run's services (call ledger, HTTP client, Keychain)"
        )
    models = registry if registry is not None else load_models()
    context = ProviderContext(settings, cache, services, models)
    return Providers(
        text=_build(real.text, context),
        critic=_build(real.critic, context),
        speech=_build(real.speech, context),
        aligner=_build(real.aligner, context),
        music=_build(real.music, context),
        sfx=_build(real.sfx, context),
        image=_build(real.image, context),
        video=_build(real.video, context),
    )


def _build[T](factory: Factory[T] | None, context: ProviderContext) -> T:
    if factory is None:  # checked above; kept so the type narrows
        raise ProviderUnavailableError("a real adapter factory is missing")
    return factory(context)
