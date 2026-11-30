"""Fake providers for offline runs and tests: no network, no spend, real media files (ADR 0011).

Every fake records its requests in `.requests`, answers the same request the same way, and
reports $0 with no ledger row. Media goes in the cache's blob store, but fakes never write the
response cache, so a later live run is never served a fake answer.
"""

from dataclasses import dataclass

from brstudio.providers.base import Providers
from brstudio.providers.cache import ResponseCache
from brstudio.providers.fakes.audio import FakeAligner, FakeMusic, FakeSfx, FakeSpeech
from brstudio.providers.fakes.media import FFmpegTools, MediaMaker
from brstudio.providers.fakes.text import FakeCritic, FakeTextLLM, Samples
from brstudio.providers.fakes.visual import FakeImage, FakeVideo

__all__ = [
    "FakeAligner",
    "FakeCritic",
    "FakeImage",
    "FakeMusic",
    "FakeProviders",
    "FakeSfx",
    "FakeSpeech",
    "FakeTextLLM",
    "FakeVideo",
    "fake_providers",
]


@dataclass(frozen=True, slots=True)
class FakeProviders:
    """One fake per capability, typed as fakes so tests can read their `.requests`."""

    text: FakeTextLLM
    critic: FakeCritic
    speech: FakeSpeech
    aligner: FakeAligner
    music: FakeMusic
    sfx: FakeSfx
    image: FakeImage
    video: FakeVideo

    def providers(self) -> Providers:
        """The same fakes as the Providers bundle stages take."""
        return Providers(
            text=self.text,
            critic=self.critic,
            speech=self.speech,
            aligner=self.aligner,
            music=self.music,
            sfx=self.sfx,
            image=self.image,
            video=self.video,
        )


def fake_providers(
    cache: ResponseCache, *, tools: FFmpegTools | None = None, samples: Samples | None = None
) -> FakeProviders:
    """A full set of fakes whose media goes into `cache`'s blob store."""
    maker = MediaMaker(cache, tools)
    return FakeProviders(
        text=FakeTextLLM(samples),
        critic=FakeCritic(samples),
        speech=FakeSpeech(maker),
        aligner=FakeAligner(maker),
        music=FakeMusic(maker),
        sfx=FakeSfx(maker),
        image=FakeImage(maker),
        video=FakeVideo(maker),
    )
