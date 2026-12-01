from collections.abc import Callable
from dataclasses import fields
from pathlib import Path

import httpx
import pytest

from brstudio.config.models import ModelRegistry, Provider
from brstudio.config.secrets import SecretStore
from brstudio.config.settings import Settings
from brstudio.errors import OfflineModeError, ProviderUnavailableError
from brstudio.providers.anthropic.critic import AnthropicCritic
from brstudio.providers.cache import ResponseCache
from brstudio.providers.elevenlabs.aligner import ElevenLabsAligner
from brstudio.providers.elevenlabs.sound import ElevenLabsMusic, ElevenLabsSfx
from brstudio.providers.elevenlabs.speech import ElevenLabsSpeech
from brstudio.providers.factory import (
    REAL_ADAPTERS,
    ProviderContext,
    RealAdapters,
    Services,
    anthropic_critic,
    build_providers,
    elevenlabs_aligner,
    elevenlabs_music,
    elevenlabs_sfx,
    elevenlabs_speech,
    higgsfield_image,
    higgsfield_video,
    openai_text,
)
from brstudio.providers.fakes import FakeTextLLM, FakeVideo
from brstudio.providers.higgsfield.image import HiggsfieldImage
from brstudio.providers.higgsfield.video import HiggsfieldVideo
from brstudio.providers.offline import require_online
from brstudio.providers.openai.text import OpenAIText
from tests.fakes.call_ledger import InMemoryCallLedger
from tests.fakes.clock import FakeClock
from tests.fakes.keyring import InMemoryKeyring

pytestmark = pytest.mark.usefixtures("isolated_config")


class Spy:
    """A real-adapter factory that records each context it's called with."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[ProviderContext] = []

    def __call__(self, context: ProviderContext) -> object:
        require_online(context.settings, self.name)  # what every real adapter's constructor does
        self.calls.append(context)
        return f"real {self.name}"


def _spies() -> tuple[RealAdapters, list[Spy]]:
    spies = [Spy(f.name) for f in fields(RealAdapters)]
    return RealAdapters(**{spy.name: spy for spy in spies}), spies  # type: ignore[arg-type]


def _settings(*, offline: bool, tmp_path: Path) -> Settings:
    return Settings(offline=offline, library_root=tmp_path / "library", _env_file=None)


def _services() -> Services:
    return Services(
        ledger=InMemoryCallLedger(),
        http=httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(500))),
        secrets=SecretStore(InMemoryKeyring()),
        clock=FakeClock(),
    )


def _registry() -> ModelRegistry:
    return ModelRegistry.model_validate({"models": {}})


def test_build_providers_offline_never_constructs_a_real_adapter(tmp_path: Path) -> None:
    real, spies = _spies()

    providers = build_providers(_settings(offline=True, tmp_path=tmp_path), real=real)

    assert [spy.calls for spy in spies] == [[] for _ in spies]
    assert isinstance(providers.text, FakeTextLLM)
    assert isinstance(providers.video, FakeVideo)


def test_build_providers_online_constructs_each_real_adapter_once(tmp_path: Path) -> None:
    real, spies = _spies()
    settings = _settings(offline=False, tmp_path=tmp_path)

    providers = build_providers(settings, services=_services(), registry=_registry(), real=real)

    assert [len(spy.calls) for spy in spies] == [1] * len(spies)
    assert str(providers.text) == "real text"
    assert spies[0].calls[0].settings is settings


def test_build_providers_online_names_every_missing_adapter(tmp_path: Path) -> None:
    real = RealAdapters()

    with pytest.raises(ProviderUnavailableError, match=r"text, critic, .*video.*--offline"):
        build_providers(_settings(offline=False, tmp_path=tmp_path), real=real)


def test_build_providers_caches_media_under_the_library(tmp_path: Path) -> None:
    real, spies = _spies()

    settings = _settings(offline=False, tmp_path=tmp_path)
    build_providers(settings, services=_services(), registry=_registry(), real=real)

    assert spies[0].calls[0].cache.root == tmp_path / "library" / "_cache"


def test_require_online_refuses_a_real_adapter_in_offline_mode(tmp_path: Path) -> None:
    with pytest.raises(OfflineModeError, match=r"OpenAIText.*offline"):
        require_online(_settings(offline=True, tmp_path=tmp_path), "OpenAIText")


def test_require_online_allows_a_real_adapter_online(tmp_path: Path) -> None:
    require_online(_settings(offline=False, tmp_path=tmp_path), "OpenAIText")


def test_build_providers_online_needs_the_run_services(tmp_path: Path) -> None:
    real, spies = _spies()

    with pytest.raises(ProviderUnavailableError, match="services"):
        build_providers(_settings(offline=False, tmp_path=tmp_path), real=real)

    assert [spy.calls for spy in spies] == [[] for _ in spies]


def test_real_adapters_build_openai_for_text(tmp_path: Path) -> None:
    context = ProviderContext(
        _settings(offline=False, tmp_path=tmp_path),
        cache=_services_cache(tmp_path),
        services=_services(),
        registry=_registry(),
    )

    assert REAL_ADAPTERS.text is openai_text
    assert isinstance(openai_text(context), OpenAIText)


def test_openai_text_refuses_to_build_offline(tmp_path: Path) -> None:
    context = ProviderContext(
        _settings(offline=True, tmp_path=tmp_path),
        cache=_services_cache(tmp_path),
        services=_services(),
        registry=_registry(),
    )

    with pytest.raises(OfflineModeError, match="OpenAIText"):
        openai_text(context)


def test_real_adapters_build_anthropic_for_the_critic(tmp_path: Path) -> None:
    context = ProviderContext(
        _settings(offline=False, tmp_path=tmp_path),
        cache=_services_cache(tmp_path),
        services=_services(),
        registry=_registry(),
    )

    assert REAL_ADAPTERS.critic is anthropic_critic
    assert isinstance(anthropic_critic(context), AnthropicCritic)


def test_anthropic_critic_refuses_to_build_offline(tmp_path: Path) -> None:
    context = ProviderContext(
        _settings(offline=True, tmp_path=tmp_path),
        cache=_services_cache(tmp_path),
        services=_services(),
        registry=_registry(),
    )

    with pytest.raises(OfflineModeError, match="AnthropicCritic"):
        anthropic_critic(context)


def _context(tmp_path: Path, *, offline: bool) -> ProviderContext:
    return ProviderContext(
        _settings(offline=offline, tmp_path=tmp_path),
        cache=_services_cache(tmp_path),
        services=_services(),
        registry=_registry(),
    )


def test_real_adapters_build_elevenlabs_for_speech(tmp_path: Path) -> None:
    context = _context(tmp_path, offline=False)

    assert REAL_ADAPTERS.speech is elevenlabs_speech
    assert isinstance(elevenlabs_speech(context), ElevenLabsSpeech)


def test_real_adapters_build_elevenlabs_for_the_aligner(tmp_path: Path) -> None:
    context = _context(tmp_path, offline=False)

    assert REAL_ADAPTERS.aligner is elevenlabs_aligner
    assert isinstance(elevenlabs_aligner(context), ElevenLabsAligner)


def test_real_adapters_build_elevenlabs_for_music_and_sfx(tmp_path: Path) -> None:
    context = _context(tmp_path, offline=False)

    assert (REAL_ADAPTERS.music, REAL_ADAPTERS.sfx) == (elevenlabs_music, elevenlabs_sfx)
    assert isinstance(elevenlabs_music(context), ElevenLabsMusic)
    assert isinstance(elevenlabs_sfx(context), ElevenLabsSfx)


@pytest.mark.parametrize(
    ("factory", "name"),
    [
        (elevenlabs_speech, "ElevenLabsSpeech"),
        (elevenlabs_aligner, "ElevenLabsAligner"),
        (elevenlabs_music, "ElevenLabsMusic"),
        (elevenlabs_sfx, "ElevenLabsSfx"),
    ],
)
def test_elevenlabs_adapters_refuse_to_build_offline(
    tmp_path: Path, factory: Callable[[ProviderContext], object], name: str
) -> None:
    with pytest.raises(OfflineModeError, match=name):
        factory(_context(tmp_path, offline=True))


def test_real_adapters_build_higgsfield_for_images_and_video(tmp_path: Path) -> None:
    context = _context(tmp_path, offline=False)

    assert (REAL_ADAPTERS.image, REAL_ADAPTERS.video) == (higgsfield_image, higgsfield_video)
    assert isinstance(higgsfield_image(context), HiggsfieldImage)
    assert isinstance(higgsfield_video(context), HiggsfieldVideo)


@pytest.mark.parametrize(
    ("factory", "name"),
    [(higgsfield_image, "HiggsfieldImage"), (higgsfield_video, "HiggsfieldVideo")],
)
def test_higgsfield_adapters_refuse_to_build_offline(
    tmp_path: Path, factory: Callable[[ProviderContext], object], name: str
) -> None:
    with pytest.raises(OfflineModeError, match=name):
        factory(_context(tmp_path, offline=True))


def test_real_adapters_cover_every_capability() -> None:
    assert [f.name for f in fields(REAL_ADAPTERS) if getattr(REAL_ADAPTERS, f.name) is None] == []


def test_build_providers_online_builds_the_real_adapters(tmp_path: Path) -> None:
    providers = build_providers(
        _settings(offline=False, tmp_path=tmp_path), services=_services(), registry=_registry()
    )

    assert isinstance(providers.text, OpenAIText)
    assert isinstance(providers.video, HiggsfieldVideo)


def _services_cache(tmp_path: Path) -> ResponseCache:
    return ResponseCache(tmp_path / "_cache")


@pytest.mark.parametrize(
    ("provider", "resends"),
    [
        (Provider.OPENAI, True),
        (Provider.ANTHROPIC, True),
        (Provider.ELEVENLABS, False),
        (Provider.HIGGSFIELD, True),
    ],
)
def test_provider_context_never_resends_an_unanswered_elevenlabs_request(
    tmp_path: Path, provider: Provider, resends: bool
) -> None:
    sender = _context(tmp_path, offline=False).sender(provider)

    assert sender.policy.resend_unanswered is resends
