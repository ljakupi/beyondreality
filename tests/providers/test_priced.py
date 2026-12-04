from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest

from brstudio.config.models import load_models
from brstudio.contracts.gate import GateResult
from brstudio.contracts.script import Script
from brstudio.providers.base import (
    AlignRequest,
    AlignResult,
    CriticRequest,
    GeneratedMedia,
    ImageRequest,
    Message,
    Providers,
    SoundRequest,
    SpeechRequest,
    TextRequest,
    VideoRequest,
)
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallSpec
from brstudio.providers.estimates import CallPlan, Capability, Estimators
from brstudio.providers.fakes import FakeCritic, FakeTextLLM
from brstudio.providers.fakes.common import free_receipt
from brstudio.providers.priced import Pricing, priced_providers
from brstudio.providers.request_hash import request_hash
from tests.providers.elevenlabs.samples import ALIGN_TEXT, VOICE_ID, align_wav
from tests.providers.higgsfield.harness import PNG_1X1
from tests.providers.higgsfield.harness import REGISTRY as HIGGSFIELD_TEST_MODELS

PRODUCTION = 7
ASK = (Message("user", "Write about Saturn's rings."),)


@dataclass(frozen=True, slots=True)
class Files:
    """Input files the estimators read: narration audio and a keyframe."""

    audio: Path
    keyframe: Path


class MediaStub:
    """Answers every media request with the same file and counts the requests it got."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.requests: list[object] = []

    def _media(self, request: object) -> GeneratedMedia:
        self.requests.append(request)
        return GeneratedMedia(self.path, "0" * 64, free_receipt(request), None, duration_s=1.0)

    async def synthesize(self, request: SpeechRequest) -> GeneratedMedia:
        return self._media(request)

    async def align(self, request: AlignRequest) -> AlignResult:
        self.requests.append(request)
        return AlignResult((), free_receipt(request))

    async def compose(self, request: SoundRequest) -> GeneratedMedia:
        return self._media(request)

    async def generate(self, request: ImageRequest | VideoRequest | SoundRequest) -> GeneratedMedia:
        return self._media(request)


class World:
    """Priced providers over the text fakes and a media stub, with the shipped models.yaml."""

    def __init__(self, tmp_path: Path) -> None:
        self.files = Files(tmp_path / "narration.wav", tmp_path / "keyframe.png")
        self.files.audio.write_bytes(align_wav())
        self.files.keyframe.write_bytes(PNG_1X1)
        self.media = MediaStub(self.files.audio)
        self.estimators = Estimators(load_models())
        self.cache = ResponseCache(tmp_path / "_cache")
        self.plan = CallPlan()
        inner = Providers(
            text=FakeTextLLM(),
            critic=FakeCritic(),
            speech=self.media,
            aligner=self.media,
            music=self.media,
            sfx=self.media,
            image=self.media,
            video=self.media,
        )
        self.providers = priced_providers(inner, Pricing(self.plan, self.estimators, self.cache))


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _text() -> TextRequest:
    return TextRequest("openai_text", ASK, production_id=PRODUCTION, max_output_tokens=4000)


def _critique(files: Files) -> CriticRequest:
    return CriticRequest(
        "anthropic_critic",
        "Grade the frame.",
        "A ringed Earth at dawn.",
        images=(files.keyframe,),
        production_id=PRODUCTION,
    )


def _speech() -> SpeechRequest:
    return SpeechRequest("elevenlabs_tts", ALIGN_TEXT, VOICE_ID, production_id=PRODUCTION)


def _align(files: Files) -> AlignRequest:
    return AlignRequest("elevenlabs_align", files.audio, ALIGN_TEXT, production_id=PRODUCTION)


def _music() -> SoundRequest:
    return SoundRequest("elevenlabs_music", "Slow ambient strings.", 45.0, PRODUCTION)


def _sfx() -> SoundRequest:
    return SoundRequest("elevenlabs_sfx", "A low whoosh.", 2.0, PRODUCTION)


def _image() -> ImageRequest:
    return ImageRequest("higgsfield_image", "Rings over a city.", 1920, 1080, seed=1)


def _video(files: Files) -> VideoRequest:
    return VideoRequest("higgsfield_video", "Slow push in.", 5.0, keyframe=files.keyframe)


type Call = Callable[[Providers, Files], Awaitable[object]]
type Expect = Callable[[Estimators, Files], CallSpec]

CASES: dict[str, tuple[Capability, Call, Expect]] = {
    "text": (
        Capability.TEXT,
        lambda p, f: p.text.generate(_text()),
        lambda e, f: e.text(_text()),
    ),
    "structured": (
        Capability.TEXT,
        lambda p, f: p.text.generate_structured(_text(), Script),
        lambda e, f: e.text(_text(), Script),
    ),
    "critic": (
        Capability.CRITIC,
        lambda p, f: p.critic.critique(_critique(f), GateResult),
        lambda e, f: e.critic(_critique(f), GateResult),
    ),
    "speech": (
        Capability.SPEECH,
        lambda p, f: p.speech.synthesize(_speech()),
        lambda e, f: e.speech(_speech()),
    ),
    "aligner": (
        Capability.ALIGNER,
        lambda p, f: p.aligner.align(_align(f)),
        lambda e, f: e.aligner(_align(f)),
    ),
    "music": (
        Capability.MUSIC,
        lambda p, f: p.music.compose(_music()),
        lambda e, f: e.music(_music()),
    ),
    "sfx": (Capability.SFX, lambda p, f: p.sfx.generate(_sfx()), lambda e, f: e.sfx(_sfx())),
    "image": (
        Capability.IMAGE,
        lambda p, f: p.image.generate(_image()),
        lambda e, f: e.image(_image()),
    ),
    "video": (
        Capability.VIDEO,
        lambda p, f: p.video.generate(_video(f)),
        lambda e, f: e.video(_video(f)),
    ),
}


@pytest.mark.parametrize(("capability", "call", "expect"), CASES.values(), ids=CASES.keys())
async def test_priced_provider_plans_the_call_at_the_real_adapters_estimate(
    world: World, capability: Capability, call: Call, expect: Expect
) -> None:
    await call(world.providers, world.files)

    spec = expect(world.estimators, world.files)
    [planned] = world.plan.calls
    assert (planned.capability, planned.provider, planned.model, planned.estimate_usd) == (
        capability,
        spec.provider,
        spec.model,
        spec.estimate_usd,
    )
    assert planned.estimate_usd > 0


async def test_priced_text_answers_with_the_wrapped_provider(world: World) -> None:
    result = await world.providers.text.generate_structured(_text(), Script)

    expected = await FakeTextLLM().generate_structured(_text(), Script)
    assert result.value == expected.value


async def test_priced_media_answers_with_the_wrapped_provider(world: World) -> None:
    media = await world.providers.image.generate(_image())

    assert (media.path, world.media.requests) == (world.files.audio, [_image()])


async def test_priced_provider_plans_a_cached_request_at_zero(world: World) -> None:
    spec = world.estimators.speech(_speech())
    await world.providers.speech.synthesize(_speech())
    _seed_cache(world.cache, spec)

    await world.providers.speech.synthesize(_speech())

    assert [(c.cached, c.cost_usd) for c in world.plan.calls] == [
        (False, spec.estimate_usd),
        (True, Decimal(0)),
    ]


async def test_priced_provider_notes_what_the_real_adapter_would_refuse(world: World) -> None:
    too_short = SoundRequest("elevenlabs_music", "A sting.", 1.0, PRODUCTION)

    await world.providers.music.compose(too_short)

    [refusal] = world.plan.refusals
    assert (refusal.capability, world.plan.calls) == (Capability.MUSIC, [])
    assert "elevenlabs_music" in refusal.problem


async def test_priced_image_lists_a_reference_the_model_cannot_take(world: World) -> None:
    referenced = ImageRequest(
        "higgsfield_image", "Rings over a city.", 1920, 1080, references=(world.files.keyframe,)
    )

    await world.providers.image.generate(referenced)

    [refusal] = world.plan.refusals
    assert (refusal.capability, world.plan.calls) == (Capability.IMAGE, [])
    assert "takes no reference images" in refusal.problem


async def test_priced_image_plans_a_reference_image_still(world: World) -> None:
    referenced = ImageRequest(
        "higgsfield_image_references",
        "Rings over the city in @image_1.",
        1920,
        1080,
        references=(world.files.keyframe,),
    )

    await world.providers.image.generate(referenced)

    [planned] = world.plan.calls
    assert (planned.capability, planned.estimate_usd) == (Capability.IMAGE, Decimal("0.0630"))


async def test_priced_video_plans_a_clip_with_an_end_frame(world: World) -> None:
    to_end = VideoRequest(
        "higgsfield_video_seedance",
        "The dome opens.",
        4.0,
        keyframe=world.files.keyframe,
        end_frame=world.files.keyframe,
    )

    await world.providers.video.generate(to_end)

    [planned] = world.plan.calls
    assert (planned.capability, planned.estimate_usd) == (Capability.VIDEO, Decimal("2.6072"))


async def test_priced_video_lists_an_end_frame_the_model_cannot_take(tmp_path: Path) -> None:
    # No shipped clip model refuses an end frame, so this prices against the Higgsfield tests'
    # registry, whose `higgsfield_video` is Kling 3.0's `kling_sound` body.
    keyframe = tmp_path / "keyframe.png"
    keyframe.write_bytes(PNG_1X1)
    plan, media = CallPlan(), MediaStub(keyframe)
    providers = priced_providers(
        Providers(FakeTextLLM(), FakeCritic(), media, media, media, media, media, media),
        Pricing(plan, Estimators(HIGGSFIELD_TEST_MODELS), ResponseCache(tmp_path / "_cache")),
    )

    await providers.video.generate(
        VideoRequest(
            "higgsfield_video", "Slow push in.", 5.0, keyframe=keyframe, end_frame=keyframe
        )
    )

    [refusal] = plan.refusals
    assert (refusal.capability, plan.calls) == (Capability.VIDEO, [])
    assert "takes no end frame" in refusal.problem


async def test_priced_provider_still_answers_a_request_it_could_not_price(world: World) -> None:
    placeholder = SpeechRequest("elevenlabs_tts", ALIGN_TEXT, "placeholder-primary")

    media = await world.providers.speech.synthesize(placeholder)

    assert (media.path, world.media.requests) == (world.files.audio, [placeholder])
    assert "placeholder" in world.plan.problems()[0]


def _seed_cache(cache: ResponseCache, spec: CallSpec) -> None:
    key = request_hash(
        provider=spec.provider, model=spec.model, params=spec.params, inputs=spec.inputs
    )
    cache.put_json(key, {"answer": "from an earlier live run"})
