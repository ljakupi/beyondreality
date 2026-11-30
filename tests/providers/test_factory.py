from dataclasses import fields
from pathlib import Path

import pytest

from brstudio.config.settings import Settings
from brstudio.errors import OfflineModeError, ProviderUnavailableError
from brstudio.providers.factory import ProviderContext, RealAdapters, build_providers
from brstudio.providers.fakes import FakeTextLLM, FakeVideo
from brstudio.providers.offline import require_online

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


def test_build_providers_offline_never_constructs_a_real_adapter(tmp_path: Path) -> None:
    real, spies = _spies()

    providers = build_providers(_settings(offline=True, tmp_path=tmp_path), real=real)

    assert [spy.calls for spy in spies] == [[] for _ in spies]
    assert isinstance(providers.text, FakeTextLLM)
    assert isinstance(providers.video, FakeVideo)


def test_build_providers_online_constructs_each_real_adapter_once(tmp_path: Path) -> None:
    real, spies = _spies()
    settings = _settings(offline=False, tmp_path=tmp_path)

    providers = build_providers(settings, real=real)

    assert [len(spy.calls) for spy in spies] == [1] * len(spies)
    assert str(providers.text) == "real text"
    assert spies[0].calls[0].settings is settings


def test_build_providers_online_names_every_missing_adapter(tmp_path: Path) -> None:
    real = RealAdapters()

    with pytest.raises(ProviderUnavailableError, match=r"text, critic, .*video.*--offline"):
        build_providers(_settings(offline=False, tmp_path=tmp_path), real=real)


def test_build_providers_caches_media_under_the_library(tmp_path: Path) -> None:
    real, spies = _spies()

    build_providers(_settings(offline=False, tmp_path=tmp_path), real=real)

    assert spies[0].calls[0].cache.root == tmp_path / "library" / "_cache"


def test_require_online_refuses_a_real_adapter_in_offline_mode(tmp_path: Path) -> None:
    with pytest.raises(OfflineModeError, match=r"OpenAIText.*offline"):
        require_online(_settings(offline=True, tmp_path=tmp_path), "OpenAIText")


def test_require_online_allows_a_real_adapter_online(tmp_path: Path) -> None:
    require_online(_settings(offline=False, tmp_path=tmp_path), "OpenAIText")
