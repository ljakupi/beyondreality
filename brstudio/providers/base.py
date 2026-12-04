"""What stages can ask providers for: one protocol per capability, with its request and result.

Stages depend on these protocols, never on a vendor adapter, so a vendor can be swapped (or
faked, #15) without touching a stage. Every adapter method runs its calls through the
CallPipeline, so each result carries a CallReceipt saying what it cost. Generated media also
carries the provider terms it was made under, for the stage to capture into `licences`.

Models are named by registry key (`model_key`, from `models.yaml`), never by vendor id.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel

from brstudio.providers.calls import CallReceipt
from brstudio.providers.licences import LicenceTerms

type Role = Literal["system", "user", "assistant"]

MAX_SEED = 2**32 - 1  # the largest seed a speech take takes


def _require(condition: bool, problem: str) -> None:
    if not condition:
        raise ValueError(problem)


@dataclass(frozen=True, slots=True)
class Message:
    """One turn of a conversation with a language model."""

    role: Role
    content: str


@dataclass(frozen=True, slots=True)
class TextRequest:
    """A language-model request. `web_search` lets the model search and cite the web."""

    model_key: str
    messages: tuple[Message, ...]
    production_id: int | None = None
    max_output_tokens: int | None = None
    web_search: bool = False

    def __post_init__(self) -> None:
        _require(bool(self.messages), "a text request needs at least one message")


@dataclass(frozen=True, slots=True)
class Citation:
    """A web source the model cited."""

    url: str
    title: str | None = None


@dataclass(frozen=True, slots=True)
class TextResult:
    """Free text from a language model."""

    text: str
    receipt: CallReceipt
    citations: tuple[Citation, ...] = ()


@dataclass(frozen=True, slots=True)
class StructuredResult[T: BaseModel]:
    """Output already validated against the Pydantic model the request asked for."""

    value: T
    receipt: CallReceipt
    citations: tuple[Citation, ...] = ()


@dataclass(frozen=True, slots=True)
class CriticRequest:
    """Something to grade against a rubric: text, and images (keyframes, thumbnails) to look at.

    It holds the rubric and the work only. There is deliberately no field for the generator's
    prompt or reasoning (red line 6): a critic judges what was made, not how.
    """

    model_key: str
    rubric: str
    subject: str
    images: tuple[Path, ...] = ()
    production_id: int | None = None
    max_output_tokens: int | None = None

    def __post_init__(self) -> None:
        _require(bool(self.rubric.strip()), "a critique needs a rubric")
        _require(bool(self.subject.strip() or self.images), "a critique needs something to grade")
        _require(
            self.max_output_tokens is None or self.max_output_tokens > 0,
            "a critique's output cap must be positive",
        )


@dataclass(frozen=True, slots=True)
class GeneratedMedia:
    """A media file a provider made, stored in the cache by its SHA-256.

    `duration_s` is set for audio and video, `width`/`height` for images and video.
    `licence` is the terms it was made under; None only for fake media, which has no
    licence and so can never be published.
    """

    path: Path
    sha256: str
    receipt: CallReceipt
    licence: LicenceTerms | None
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class SpeechRequest:
    """Narration to speak, in a brand-bible voice. A `seed` asks for another take."""

    model_key: str
    text: str
    voice_id: str
    settings: Mapping[str, float] = field(default_factory=dict)
    production_id: int | None = None
    seed: int | None = None

    def __post_init__(self) -> None:
        _require(bool(self.text.strip()), "speech needs text to speak")
        _require(self.seed is None or 0 <= self.seed <= MAX_SEED, "a seed is 0 to 2**32 - 1")


@dataclass(frozen=True, slots=True)
class WordTiming:
    """When one word is spoken in an audio file."""

    text: str
    start_s: float
    end_s: float


@dataclass(frozen=True, slots=True)
class AlignRequest:
    """Audio and the text it speaks, to time each word."""

    model_key: str
    audio: Path
    text: str
    production_id: int | None = None


@dataclass(frozen=True, slots=True)
class AlignResult:
    """Word timings for the whole text, in order.

    `loss` is the aligner's own confidence measure for the whole text (lower is better), for a
    gate's `alignment_loss`; None when the aligner reports none (the fake).
    """

    words: tuple[WordTiming, ...]
    receipt: CallReceipt
    loss: float | None = None


@dataclass(frozen=True, slots=True)
class SoundRequest:
    """A music bed or a sound effect, described in words, of a given length."""

    model_key: str
    prompt: str
    duration_s: float
    production_id: int | None = None

    def __post_init__(self) -> None:
        _require(self.duration_s > 0, "a sound needs a positive duration")


@dataclass(frozen=True, slots=True)
class ImageRequest:
    """A still image (a keyframe) from a prompt, optionally guided by reference images.

    `references` are images the model follows for style or subject, in order: the prompt names
    them `@image_1`, `@image_2`… Only a model whose registry format takes references accepts any.
    """

    model_key: str
    prompt: str
    width: int
    height: int
    seed: int | None = None
    production_id: int | None = None
    references: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        _require(self.width > 0 and self.height > 0, "an image needs a positive size")


@dataclass(frozen=True, slots=True)
class VideoRequest:
    """A video clip from a prompt, optionally animating a keyframe image towards an end frame.

    `end_frame` is the clip's last frame, so an action ends where the storyboard wants it; only a
    model whose registry format takes one accepts it.
    """

    model_key: str
    prompt: str
    duration_s: float
    keyframe: Path | None = None
    seed: int | None = None
    production_id: int | None = None
    end_frame: Path | None = None

    def __post_init__(self) -> None:
        _require(self.duration_s > 0, "a clip needs a positive duration")


class TextLLM(Protocol):
    """Writes text (research, scripts, packaging)."""

    async def generate(self, request: TextRequest) -> TextResult:
        """Free text."""
        ...

    async def generate_structured[T: BaseModel](
        self, request: TextRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """Output in `schema`'s shape, validated with it. Invalid output raises."""
        ...


class Critic(Protocol):
    """Grades another model's output (red line 6: never the model that produced it)."""

    async def critique[T: BaseModel](
        self, request: CriticRequest, schema: type[T]
    ) -> StructuredResult[T]:
        """A verdict in `schema`'s shape, from the rubric, the text and any images."""
        ...


class SpeechSynthesizer(Protocol):
    """Speaks narration."""

    async def synthesize(self, request: SpeechRequest) -> GeneratedMedia:
        """An audio file of the text, spoken."""
        ...


class Aligner(Protocol):
    """Times each spoken word (forced alignment), for captions and cuts."""

    async def align(self, request: AlignRequest) -> AlignResult:
        """Every word of the text with its start and end."""
        ...


class MusicGenerator(Protocol):
    """Composes music beds."""

    async def compose(self, request: SoundRequest) -> GeneratedMedia:
        """An audio file of music."""
        ...


class SfxGenerator(Protocol):
    """Makes sound effects."""

    async def generate(self, request: SoundRequest) -> GeneratedMedia:
        """An audio file of the effect."""
        ...


class ImageGenerator(Protocol):
    """Makes still images."""

    async def generate(self, request: ImageRequest) -> GeneratedMedia:
        """An image file."""
        ...


class VideoGenerator(Protocol):
    """Makes video clips, usually as an async job."""

    async def generate(self, request: VideoRequest) -> GeneratedMedia:
        """A video file."""
        ...


@dataclass(frozen=True, slots=True)
class Providers:
    """One provider per capability: what a run's stages are given (build_providers)."""

    text: TextLLM
    critic: Critic
    speech: SpeechSynthesizer
    aligner: Aligner
    music: MusicGenerator
    sfx: SfxGenerator
    image: ImageGenerator
    video: VideoGenerator
