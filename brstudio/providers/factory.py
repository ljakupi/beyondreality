"""Which providers a run gets: the fakes in offline mode, the real adapters otherwise.

Offline mode (BR_OFFLINE=1 or `br --offline`) never constructs a real adapter, and every real
adapter calls `require_online()` in its constructor, so one can't be built by accident either.
"""

from collections.abc import Callable
from dataclasses import dataclass, fields

from brstudio.config.settings import Settings
from brstudio.errors import OfflineModeError, ProviderUnavailableError
from brstudio.logging import get_logger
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
from brstudio.providers.fakes import fake_providers

CACHE_DIR = "_cache"


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """What a real adapter's factory is given to build it."""

    settings: Settings
    cache: ResponseCache


type Factory[T] = Callable[[ProviderContext], T]


@dataclass(frozen=True, slots=True)
class RealAdapters:
    """A factory per capability for the real adapters. Each vendor issue (#16-#20) adds its own."""

    text: Factory[TextLLM] | None = None
    critic: Factory[Critic] | None = None
    speech: Factory[SpeechSynthesizer] | None = None
    aligner: Factory[Aligner] | None = None
    music: Factory[MusicGenerator] | None = None
    sfx: Factory[SfxGenerator] | None = None
    image: Factory[ImageGenerator] | None = None
    video: Factory[VideoGenerator] | None = None


# The adapters that exist today: none yet, so only offline runs work until #16-#20 land.
REAL_ADAPTERS = RealAdapters()


def require_online(settings: Settings, adapter: str) -> None:
    """Refuse to build a real adapter while offline mode is on. Real adapters call this first."""
    if settings.offline:
        raise OfflineModeError(
            f"{adapter} calls a paid API, and offline mode is on (BR_OFFLINE or --offline)"
        )


def build_providers(settings: Settings, *, real: RealAdapters = REAL_ADAPTERS) -> Providers:
    """The providers for a run, with media cached under `<library_root>/_cache`."""
    context = ProviderContext(settings, ResponseCache(settings.library_root / CACHE_DIR))
    if settings.offline:
        get_logger().info("providers.offline", cache=str(context.cache.root))
        return fake_providers(context.cache).providers()
    missing = [f.name for f in fields(real) if getattr(real, f.name) is None]
    if missing:
        raise ProviderUnavailableError(
            f"no real adapter yet for: {', '.join(missing)}. "
            "They arrive with issues #16-#20; until then run with --offline."
        )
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
