import asyncio
import shutil
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from brstudio.config.models import Provider, ProviderLimits
from brstudio.contracts.asset import Resolution
from brstudio.contracts.base import FileRef
from brstudio.contracts.keyframes import Keyframes, ShotKeyframe, SubjectReference
from brstudio.contracts.narration import Narration, ShotTiming
from brstudio.contracts.samples import load_sample
from brstudio.contracts.storyboard import (
    CameraMove,
    Scene,
    Shot,
    ShotTier,
    Storyboard,
    VisualNote,
)
from brstudio.contracts.visuals import Visuals
from brstudio.errors import BudgetPausedError, StageInputError
from brstudio.hashing import sha256_file, sha256_hex
from brstudio.providers.base import GeneratedMedia, ImageRequest, VideoGenerator, VideoRequest
from brstudio.providers.fakes import FakeProviders
from brstudio.stages import visuals
from brstudio.stages.base import Made, StageContext, Upstream
from brstudio.stages.shot_prompts import clip_prompt, keep_identical
from tests.stages.conftest import FLAT, FLAT_LOOK, REFERENCE_IMAGE, RINGS, MakeContext

NARRATION = load_sample(Narration)
STYLE = "Kodak Portra 400 look, natural colour, fine grain"
LEAD_IN = "Film still from a large-format science documentary, shot on ARRI Alexa 65:"


def _shot(shot_id: str, prompt: str = "Rings over a city.") -> Shot:
    return Shot(
        id=shot_id,
        line_ids=("h1",),
        duration_s=4.0,
        prompt=prompt,
        negative_prompt=None,
        camera_move=CameraMove.PUSH_IN,
        atmosphere="dusk",
        motion="Leaves sway in a light breeze; the ring stays rigid and still.",
        tier=ShotTier.MOTION,
        subjects=(),
    )


def _still(shot: Shot) -> FileRef:
    """The saved still of `shot`, named by its prompt, so equal shots share one still."""
    digest = sha256_hex(shot.prompt.encode())
    return FileRef(path=f"images/kf-{digest[:8]}.png", sha256=digest)


def _setup(*shots: Shot, fitted_s: float = 2.2) -> Upstream:
    """A storyboard of `shots`, a saved still for each, and a narration fitting each shot to
    `fitted_s` on screen."""
    board = Storyboard(
        schema_version="2.3",
        style=STYLE,
        visual_notes=(),
        scenes=(Scene(id="sc1", description="The sky.", shots=shots),),
    )
    timings = tuple(
        ShotTiming(id=shot.id, at_s=n * fitted_s, duration_s=fitted_s)
        for n, shot in enumerate(shots)
    )
    # model_copy skips validation: the gate only reads the fitted shots.
    narration = NARRATION.model_copy(update={"shots": timings})
    stills = Keyframes(
        schema_version="1.1",
        look="cinematic-realism",
        references=(),
        shots=tuple(ShotKeyframe(id=s.id, keyframe=_still(s), seed=None) for s in shots),
    )
    return Upstream().adding(board).adding(stills).adding(narration)


THREE = (_shot("sh1", "Rings at dawn."), _shot("sh2", "Rings at noon."), _shot("sh3", "Dusk."))


def _context(make_context: MakeContext, upstream: Upstream, **kwargs: object) -> StageContext:
    return make_context("visuals", upstream=upstream, **kwargs)


async def _run(ctx: StageContext) -> Made[Visuals]:
    return await visuals.run(ctx, visuals.inputs(ctx, ctx.upstream))


def _with_spec(artifact: Visuals, shot: int, **spec: object) -> Visuals:
    entries = list(artifact.shots)
    entries[shot] = entries[shot].model_copy(
        update={"spec": entries[shot].spec.model_copy(update=spec)}
    )
    return artifact.model_copy(update={"shots": tuple(entries)})


# --- run ----------------------------------------------------------------------------------


async def test_visuals_run_makes_a_clip_for_every_shot_from_its_saved_still(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, _setup(*THREE)))

    artifact = Visuals.model_validate_json(made.artifact.model_dump_json())
    assert [s.id for s in artifact.shots] == ["sh1", "sh2", "sh3"]
    for entry, shot in zip(artifact.shots, THREE, strict=True):
        assert (entry.keyframe, entry.keyframe_seed) == (_still(shot), None)
        assert entry.clip.path == f"video/{entry.id}-{entry.clip.sha256[:8]}.mp4"
    assert [m.name for m in made.media] == [entry.clip.path for entry in artifact.shots]


async def test_visuals_run_makes_no_image_calls_on_a_first_attempt(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_context(make_context, _setup(*THREE)))

    assert (len(fakes.image.requests), len(fakes.video.requests)) == (0, 3)


async def test_visuals_run_hands_over_clips_that_match_the_artifacts_hashes(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, _setup(*THREE)))

    refs = {entry.clip.path: entry.clip.sha256 for entry in made.artifact.shots}
    assert {named.name: sha256_file(named.media.path) for named in made.media} == refs


async def test_visuals_run_records_each_clips_spec_as_ffprobe_reads_it(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, _setup(*THREE)))

    spec = made.artifact.shots[0].spec
    assert (spec.resolution, spec.fps) == (Resolution(width=1920, height=1080), 30)
    assert spec.duration_s == pytest.approx(3.0, abs=0.01)  # 2.2 s + 0.5 s handle, rounded up


async def test_visuals_run_asks_the_looks_video_model_for_a_clip_from_the_saved_still(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    shot = _shot("sh1")
    await _run(_context(make_context, _setup(shot)))

    (clip,) = fakes.video.requests
    assert clip.model_key == "higgsfield_video"
    assert clip.prompt == (
        "Leaves sway in a light breeze; the ring stays rigid and still. Camera: slow push in."
    )
    assert (clip.duration_s, clip.keyframe, clip.production_id) == (
        3.0,
        RINGS.folder / _still(shot).path,
        7,
    )


async def test_visuals_run_makes_every_clip_on_the_looks_video_model(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_context(make_context, _setup(*THREE), look=FLAT))

    assert {r.model_key for r in fakes.video.requests} == {"higgsfield_video_seedance"}
    # Seedance makes 4 to 30 s, so a 2.2 s shot asks the shortest clip it makes.
    assert {r.duration_s for r in fakes.video.requests} == {4.0}


async def test_visuals_run_sends_two_identical_shots_as_one_request_each(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    made = await _run(_context(make_context, _setup(_shot("sh1"), _shot("sh2"))))

    assert len(fakes.video.requests) == 1
    first, second = made.artifact.shots
    assert first.clip.sha256 == second.clip.sha256
    assert [m.name for m in made.media] == [first.clip.path, second.clip.path]


async def test_visuals_run_twice_makes_identical_requests(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    await _run(_context(make_context, _setup(*THREE)))
    first = (list(fakes.image.requests), list(fakes.video.requests))
    fakes.image.requests.clear()
    fakes.video.requests.clear()

    await _run(_context(make_context, _setup(*THREE)))

    assert (fakes.image.requests, fakes.video.requests) == first


class _Tracked:
    """Wraps a fake image or video provider, counting the calls in flight across both."""

    def __init__(self, inner: object, counter: "_Counter") -> None:
        self._inner = inner
        self._counter = counter

    async def generate(self, request: ImageRequest | VideoRequest) -> GeneratedMedia:
        self._counter.running += 1
        self._counter.peak = max(self._counter.peak, self._counter.running)
        try:
            await asyncio.sleep(0.02)
            result: GeneratedMedia = await self._inner.generate(request)  # type: ignore[attr-defined]
            return result
        finally:
            self._counter.running -= 1


class _Counter:
    running = 0
    peak = 0


@pytest.mark.parametrize("limit", [1, 2])
async def test_visuals_run_never_exceeds_the_providers_concurrency_limit(
    make_context: MakeContext, fakes: FakeProviders, limit: int
) -> None:
    shots = tuple(_shot(f"sh{n}", f"Rings, view {n}.") for n in range(1, 7))
    ctx = _context(make_context, _setup(*shots))
    counter = _Counter()
    providers = replace(
        ctx.providers,
        image=_Tracked(fakes.image, counter),
        video=_Tracked(fakes.video, counter),
    )
    limits = {Provider.HIGGSFIELD: ProviderLimits(max_concurrent=limit)}
    registry = ctx.registry.model_copy(update={"providers": limits})

    await _run(replace(ctx, providers=providers, registry=registry))

    assert counter.peak == limit
    assert len(fakes.video.requests) == 6


class _PausesOn:
    """A fake video provider whose budget pauses on one still."""

    def __init__(self, inner: VideoGenerator, still: FileRef) -> None:
        self._inner, self._still = inner, still

    async def generate(self, request: VideoRequest) -> GeneratedMedia:
        if request.keyframe == RINGS.folder / self._still.path:
            raise BudgetPausedError(
                "spending paused at 90% of the budget",
                production_id=7,
                budget_usd=Decimal(20),
                spent_usd=Decimal(18),
                estimate_usd=Decimal("0.006"),
            )
        return await self._inner.generate(request)


async def test_visuals_run_raises_a_budget_pause_as_itself(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = _context(make_context, _setup(*THREE))
    pauses = _PausesOn(fakes.video, _still(THREE[2]))
    paused = replace(ctx, providers=replace(ctx.providers, video=pauses))

    with pytest.raises(BudgetPausedError, match="paused at 90%"):
        await _run(paused)


# --- gate ---------------------------------------------------------------------------------


async def test_visuals_gate_passes_clips_that_meet_the_spec(make_context: MakeContext) -> None:
    ctx = _context(make_context, _setup(*THREE))
    made = await _run(ctx)

    result = await visuals.gate(ctx, made.artifact)

    assert result.passed, result.feedback
    assert result.scores["clips_within_spec"] == 1.0


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ({"resolution": Resolution(width=640, height=360)}, "Shot sh2's clip is 360p, below 1080p"),
        ({"resolution": Resolution(width=1080, height=1080)}, "is 1080x1080, not 16:9"),
        ({"fps": 12.0}, "runs at 12 fps, outside 23.9-60 fps"),
        ({"duration_s": 2.0}, "runs 2.00 s, shorter than its 2.20 s on screen"),
    ],
)
async def test_visuals_gate_fails_a_clip_outside_the_spec(
    make_context: MakeContext, spec: dict[str, object], message: str
) -> None:
    ctx = _context(make_context, _setup(*THREE))
    made = await _run(ctx)

    result = await visuals.gate(ctx, _with_spec(made.artifact, 1, **spec))

    assert not result.passed
    assert len(result.feedback) == 1
    assert message in result.feedback[0]
    assert not result.escalate
    assert result.scores["clips_within_spec"] == pytest.approx(2 / 3)


async def test_visuals_gate_escalates_a_shot_longer_than_the_longest_clip(
    make_context: MakeContext,
) -> None:
    made = await _run(_context(make_context, _setup(_shot("sh1"), fitted_s=29.6)))  # a 30 s clip
    ctx = _context(make_context, _setup(_shot("sh1"), fitted_s=30.5))

    result = await visuals.gate(ctx, made.artifact)

    assert made.artifact.shots[0].requested_s == 30.0
    assert result.escalate
    assert "longer than the 30 s clip the video model can make" in result.feedback[0]


async def test_visuals_refuses_a_shot_longer_than_the_longest_clip_before_any_call(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    ctx = _context(make_context, _setup(_shot("sh1"), _shot("sh2", "Dusk."), fitted_s=32.0))

    with pytest.raises(StageInputError, match=r"sh1 \(32\.00 s\), sh2 \(32\.00 s\)\. Split"):
        await visuals.STAGE.attempt(ctx)

    assert (fakes.image.requests, fakes.video.requests) == ([], [])


async def test_visuals_measures_a_long_shot_against_the_longest_whole_second_clip(
    make_context: MakeContext,
) -> None:
    ctx = _context(make_context, _setup(_shot("sh1"), fitted_s=15.3))
    spec = ctx.registry.get("higgsfield_video")
    limits = spec.limits.model_copy(update={"max_clip_s": 15.5})
    models = {**ctx.registry.models, "higgsfield_video": spec.model_copy(update={"limits": limits})}
    registry = ctx.registry.model_copy(update={"models": models})

    with pytest.raises(StageInputError, match="longer than the 15 s clip"):
        visuals.inputs(replace(ctx, registry=registry), ctx.upstream)


async def test_visuals_gate_fails_clips_that_arent_the_fitted_shots(
    make_context: MakeContext,
) -> None:
    ctx = _context(make_context, _setup(*THREE))
    made = await _run(ctx)
    two = made.artifact.model_copy(update={"shots": made.artifact.shots[:2]})

    result = await visuals.gate(ctx, two)

    assert "don't match the fitted shots" in result.feedback[0]


# --- retry --------------------------------------------------------------------------------


async def test_visuals_retry_redoes_only_the_shot_that_failed_its_spec(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    upstream = _setup(*THREE)
    first = await _run(_context(make_context, upstream))
    failed = _with_spec(first.artifact, 1, fps=12.0)
    fakes.image.requests.clear()
    fakes.video.requests.clear()
    ctx = replace(
        _context(make_context, upstream, attempt=2, feedback=("fps",), previous=failed),
        previous_media=first.media,
    )

    made = await _run(ctx)

    assert [(r.prompt, r.seed) for r in fakes.image.requests] == [
        (f"{LEAD_IN} Rings at noon. Atmosphere: dusk. {STYLE}.", 2)
    ]
    assert len(fakes.video.requests) == 1
    kept = (made.artifact.shots[0], made.artifact.shots[2])
    assert kept == (first.artifact.shots[0], first.artifact.shots[2])
    retaken = made.artifact.shots[1]
    assert retaken.keyframe_seed == 2
    assert retaken.keyframe.path == f"images/kf-sh2-{retaken.keyframe.sha256[:8]}.png"
    assert (await visuals.gate(ctx, made.artifact)).passed
    assert [m.name for m in made.media] == [
        first.artifact.shots[0].clip.path,
        retaken.keyframe.path,
        retaken.clip.path,
        first.artifact.shots[2].clip.path,
    ]


async def test_visuals_retry_takes_a_still_unlike_one_a_keyframes_retry_saved(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    board_and_narration = _setup(*THREE)
    saved = board_and_narration.require(Keyframes)
    retaken = tuple(entry.model_copy(update={"seed": 2}) for entry in saved.shots)
    upstream = board_and_narration.adding(saved.model_copy(update={"shots": retaken}))
    first = await _run(_context(make_context, upstream))
    ctx = replace(
        _context(
            make_context,
            upstream,
            attempt=2,
            feedback=("fps",),
            previous=_with_spec(first.artifact, 1, fps=12.0),
        ),
        previous_media=first.media,
    )

    made = await _run(ctx)

    assert [r.seed for r in fakes.image.requests] == [4]
    assert made.artifact.shots[1].keyframe_seed == 4


async def test_visuals_retry_asks_the_looks_image_model_and_references_for_a_new_still(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path
) -> None:
    upstream = _setup(*THREE)
    first = await _run(_context(make_context, upstream, look=FLAT))
    ctx = replace(
        _context(
            make_context,
            upstream,
            attempt=2,
            feedback=("fps",),
            previous=_with_spec(first.artifact, 1, fps=12.0),
            look=FLAT,
        ),
        previous_media=first.media,
    )

    await _run(ctx)

    (still,) = fakes.image.requests
    assert (still.model_key, still.references) == (
        "higgsfield_image_references",
        (brand_dir / "looks" / FLAT / "style.png",),
    )
    assert still.prompt.startswith(FLAT_LOOK.lead_in)


def _in_folder(ctx: StageContext, folder: Path) -> StageContext:
    return replace(ctx, production=replace(ctx.production, folder=folder))


async def test_visuals_retry_sends_a_new_still_the_saved_subject_reference(
    make_context: MakeContext, fakes: FakeProviders, brand_dir: Path, tmp_path: Path
) -> None:
    # The woman is in sh1 and sh2, so the keyframes stage saved a reference still of her.
    woman = VisualNote(
        subject="The woman", appearance="Tall.", motion="Still.", pitfalls="none", reference=True
    )
    shots = tuple(s.model_copy(update={"subjects": ("The woman",)}) for s in THREE[:2])
    plain = _setup(*shots, THREE[2])
    board = plain.require(Storyboard).model_copy(update={"visual_notes": (woman,)})
    still = tmp_path / "images" / "ref-the-woman-c1c1c1c1.png"
    still.parent.mkdir()
    shutil.copy(REFERENCE_IMAGE, still)
    saved = SubjectReference(
        subject="The woman",
        still=FileRef(path="images/ref-the-woman-c1c1c1c1.png", sha256=sha256_file(still)),
        seed=None,
    )
    keyframes = plain.require(Keyframes).model_copy(update={"references": (saved,)})
    upstream = plain.adding(board).adding(keyframes)
    first = await _run(_in_folder(_context(make_context, upstream, look=FLAT), tmp_path))
    previous = _with_spec(first.artifact, 1, fps=12.0)
    ctx = _context(
        make_context, upstream, attempt=2, feedback=("fps",), previous=previous, look=FLAT
    )

    await _run(replace(_in_folder(ctx, tmp_path), previous_media=first.media))

    (request,) = fakes.image.requests
    assert request.references == (brand_dir / "looks" / FLAT / "style.png", still)
    assert keep_identical("The woman", 2) in request.prompt


@pytest.mark.parametrize(("saved", "attempt", "seed"), [(None, 2, 2), (2, 2, 4), (0, 2, 2)])
def test_retake_seed_never_repeats_the_saved_stills(
    saved: int | None, attempt: int, seed: int
) -> None:
    assert visuals.retake_seed(saved, attempt) == seed


async def test_visuals_retry_redoes_a_kept_shot_whose_files_it_wasnt_given(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    upstream = _setup(*THREE)
    first = await _run(_context(make_context, upstream))
    fakes.image.requests.clear()
    ctx = _context(
        make_context,
        upstream,
        attempt=2,
        feedback=("fps",),
        previous=_with_spec(first.artifact, 1, fps=12.0),
    )

    await _run(ctx)  # no previous_media: nothing can be kept

    assert len(fakes.image.requests) == 3


async def test_visuals_retry_asks_a_second_longer_for_a_clip_that_fell_short(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    upstream = _setup(*THREE)
    first = await _run(_context(make_context, upstream))
    short = _with_spec(first.artifact, 1, duration_s=2.0)  # asked 3 s for 2.2 s on screen
    fakes.video.requests.clear()
    ctx = replace(
        _context(make_context, upstream, attempt=2, feedback=("short",), previous=short),
        previous_media=first.media,
    )

    made = await _run(ctx)

    assert [r.duration_s for r in fakes.video.requests] == [4.0]
    assert made.artifact.shots[1].requested_s == 4.0


async def test_visuals_retry_cant_ask_past_the_longest_clip(
    make_context: MakeContext, fakes: FakeProviders
) -> None:
    upstream = _setup(_shot("sh1"), fitted_s=29.6)  # already asks the longest clip, 30 s
    first = await _run(_context(make_context, upstream))
    short = _with_spec(first.artifact, 0, duration_s=29.0)
    fakes.video.requests.clear()
    ctx = replace(
        _context(make_context, upstream, attempt=2, feedback=("short",), previous=short),
        previous_media=first.media,
    )

    await _run(ctx)

    assert [r.duration_s for r in fakes.video.requests] == [30.0]


# --- helpers ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fitted", "length"),
    [(4.2, 5.0), (4.5, 5.0), (0.8, 3.0), (14.6, 15.0), (17.0, 15.0)],
)
def test_clip_length_covers_the_shot_and_its_handle_within_the_models_limits(
    fitted: float, length: float
) -> None:
    assert visuals.clip_length(fitted, 3, 15) == length


def test_clip_prompt_directs_the_motion_and_the_camera_not_the_still() -> None:
    shot = _shot("sh1", prompt="A palm-lined beach at dusk under a thin silver ring.")

    prompt = clip_prompt(shot)

    assert prompt == (
        "Leaves sway in a light breeze; the ring stays rigid and still. Camera: slow push in."
    )


def test_clip_prompt_ends_with_what_must_not_appear() -> None:
    shot = _shot("sh1").model_copy(update={"negative_prompt": "aurora, light beams, text"})

    assert clip_prompt(shot).endswith("Must not appear: aurora, light beams, text.")
