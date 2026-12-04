"""Stage 8, visuals v0: a keyframe per shot, then a clip animated from it.

Every shot is an image-to-video clip on one model until tiers arrive (M7). Keyframes are made
first, then clips, each phase fanned out under the provider's concurrency cap with equal
requests sent once (`fanout`). A clip is asked for the shot's fitted time on screen (from the
narration) plus a handle for a crossfade (ADR 0009), within the video model's clip limits.
`run` reads every clip's spec with FFprobe into the artifact, so the gate is a pure check of
size, aspect, frame rate and length. A retry redoes only the shots with problems, with a new
keyframe seed (the video endpoint takes no seed), and keeps the others' files. An image model
without a seed field makes the seed a take number: it changes the request, not the body, so a
retake is a fresh still rather than the cached one (ADR 0027).
"""

import asyncio
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace

from brstudio.contracts.base import FileRef
from brstudio.contracts.gate import GateResult
from brstudio.contracts.narration import Narration
from brstudio.contracts.storyboard import CameraMove, Shot, Storyboard
from brstudio.contracts.visuals import ClipSpec, ShotVisual, Visuals
from brstudio.errors import StageInputError
from brstudio.media.image import image_suffix
from brstudio.media.video import probe_clip
from brstudio.providers.base import GeneratedMedia, ImageRequest, VideoRequest
from brstudio.stages.base import Made, NamedMedia, StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.fanout import ProviderSemaphores, fan_out
from brstudio.stages.visual_checks import (
    LENGTH_TOLERANCE_S,
    SpecLimits,
    find_problems,
    spec_limits,
)

NAME = "visuals"
# Registry keys from models.yaml (red line 8).
IMAGE_MODEL_KEY = "higgsfield_image"
VIDEO_MODEL_KEY = "higgsfield_video"
# The master's frame, the smallest keyframe asked for. The still may come back larger (2k on the
# shipped model); the clip model takes its shape, and gate 8 checks the clip, not the still.
KEYFRAME_SIZE = (1920, 1080)
# Source asked for beyond the shot's time on screen, so the edit has room for a crossfade
# centred on the cut (ADR 0009). The video model rounds up to whole seconds anyway.
HANDLE_S = 0.5
PROBES_AT_ONCE = 4  # FFprobe runs locally and briefly
CAMERA = {
    CameraMove.STATIC: "locked-off camera, no camera movement",
    CameraMove.PUSH_IN: "slow push in",
    CameraMove.PULL_OUT: "slow pull out",
    CameraMove.PAN_LEFT: "slow pan left",
    CameraMove.PAN_RIGHT: "slow pan right",
    CameraMove.TILT_UP: "slow tilt up",
    CameraMove.TILT_DOWN: "slow tilt down",
    CameraMove.ORBIT: "slow orbit around the subject",
    CameraMove.TRACKING: "tracking shot following the subject",
}


@dataclass(frozen=True, slots=True)
class ShotPlan:
    """One shot to make: its storyboard entry, its fitted time on screen and the clip to ask for."""

    shot: Shot
    fitted_s: float
    requested_s: float
    style: str  # the film's look, added to the keyframe prompt


@dataclass(frozen=True, slots=True)
class VisualsInputs:
    """Every shot in screen order with its plan, the model's longest clip and the spec limits."""

    plans: tuple[ShotPlan, ...]
    max_clip_s: float | None
    limits: SpecLimits


def inputs(ctx: StageContext, upstream: Upstream) -> VisualsInputs:
    """The narration's fitted shots, joined to the storyboard's, with the clip to ask for each.

    A shot on screen longer than the video model's longest clip is refused here, before any
    call is paid for: no clip can fill it, so the storyboard has to split it (ADR 0021).
    """
    board = upstream.require(Storyboard)
    narration = upstream.require(Narration)
    shots = {shot.id: shot for shot in board.shots}
    missing = [timing.id for timing in narration.shots if timing.id not in shots]
    if missing:
        raise StageInputError(f"the narration fits shots the storyboard lacks: {missing}")
    model = ctx.registry.get(VIDEO_MODEL_KEY).limits
    longest = math.floor(model.max_clip_s) if model.max_clip_s is not None else None
    too_long = [t for t in narration.shots if longest is not None and t.duration_s > longest]
    if too_long:
        named = ", ".join(f"{t.id} ({t.duration_s:.2f} s)" for t in too_long)
        raise StageInputError(
            f"shots on screen longer than the {longest} s clip the video model can make (whole "
            f"seconds): {named}. Split them in the storyboard."
        )
    lengths = {
        t.id: clip_length(t.duration_s, model.min_clip_s, model.max_clip_s) for t in narration.shots
    }
    plans = tuple(
        ShotPlan(shots[t.id], t.duration_s, lengths[t.id], board.style) for t in narration.shots
    )
    return VisualsInputs(plans=plans, max_clip_s=model.max_clip_s, limits=spec_limits(ctx))


def clip_length(fitted_s: float, min_s: float | None, max_s: float | None) -> float:
    """Whole seconds covering the shot plus its handle, within the model's limits."""
    want = math.ceil(round(fitted_s + HANDLE_S, 6))
    if min_s is not None:
        want = max(want, math.ceil(min_s))
    if max_s is not None:
        want = min(want, math.floor(max_s))
    return float(want)


def keyframe_prompt(shot: Shot, style: str) -> str:
    """What the still shows, with the shot's mood and light, the film's look and what must not
    appear. The look and the exclusions are added here, not left to the storyboard model to
    copy into every prompt (#123)."""
    parts = [shot.prompt.strip(), f"Atmosphere: {_sentence(shot.atmosphere)}", _sentence(style)]
    return " ".join([*parts, *_exclusions(shot)])


def clip_prompt(shot: Shot) -> str:
    """How the clip moves: the shot's motion and the camera's, and what must not appear. The
    keyframe already shows the scene; describing it again let the video model invent motion of
    its own (#123). Neither Kling model takes a negative prompt, so exclusions go in the text."""
    parts = [shot.motion.strip(), f"Camera: {CAMERA[shot.camera_move]}."]
    return " ".join([*parts, *_exclusions(shot)])


def _exclusions(shot: Shot) -> list[str]:
    """The shot's "Must not appear" sentence, or nothing when it names none."""
    if shot.negative_prompt is None:
        return []
    return [f"Must not appear: {_sentence(shot.negative_prompt)}"]


def _sentence(text: str) -> str:
    """`text` stripped and ending in one full stop."""
    return text.strip().rstrip(".") + "."


# --- the stage -----------------------------------------------------------------------


async def gate(ctx: StageContext, artifact: Visuals) -> GateResult:
    """Gate v0: the schema, then each clip's spec against its fitted shot. No critic."""
    schema = schema_gate(artifact)
    if not schema.passed:
        return schema
    narration = ctx.upstream.require(Narration)
    problems = find_problems(artifact, narration, spec_limits(ctx))
    within = len(artifact.shots) - len({p.shot_id for p in problems if p.shot_id is not None})
    return GateResult(
        schema_version="1.0",
        passed=not problems,
        scores={**schema.scores, "clips_within_spec": max(within, 0) / len(artifact.shots)},
        feedback=tuple(p.message for p in problems),
        escalate=any(p.escalate for p in problems),
    )


type Made1 = tuple[ShotVisual, tuple[NamedMedia, ...]]


async def run(ctx: StageContext, inputs: VisualsInputs) -> Made[Visuals]:
    """Make each shot's keyframe and clip; on a retry, only the shots with problems."""
    previous = ctx.previous_as(Visuals) if ctx.attempt > 1 else None
    kept, todo = _split(ctx, inputs, previous)
    seed = ctx.attempt if previous is not None else None
    made = await _make(ctx, todo, seed) if todo else {}
    entries: list[ShotVisual] = []
    media: list[NamedMedia] = []
    for plan in inputs.plans:
        entry, files = kept.get(plan.shot.id) or made[plan.shot.id]
        entries.append(entry)
        media.extend(files)
    ctx.log.info(
        "visuals.made", shots=len(entries), regenerated=[p.shot.id for p in todo], seed=seed
    )
    return Made(Visuals(schema_version="1.0", shots=tuple(entries)), tuple(media))


def _split(
    ctx: StageContext, inputs: VisualsInputs, previous: Visuals | None
) -> tuple[dict[str, Made1], list[ShotPlan]]:
    """The shots to keep from the previous attempt (with their files), and the ones to make.

    On a first attempt every shot is made. On a retry a shot is kept unless the gate found a
    problem with it, or its files weren't handed over. A clip that came back shorter than its
    shot is asked for a second longer, within the model's longest clip.
    """
    if previous is None:
        return {}, list(inputs.plans)
    narration = ctx.upstream.require(Narration)
    failing = {p.shot_id for p in find_problems(previous, narration, inputs.limits)}
    files = {named.name: named for named in ctx.previous_media}
    before = {entry.id: entry for entry in previous.shots}
    kept: dict[str, Made1] = {}
    todo: list[ShotPlan] = []
    for plan in inputs.plans:
        entry = before.get(plan.shot.id)
        if entry is not None and None not in failing and entry.id not in failing:
            keyframe, clip = files.get(entry.keyframe.path), files.get(entry.clip.path)
            if keyframe is not None and clip is not None:
                kept[entry.id] = (entry, (keyframe, clip))
                continue
        todo.append(_longer_if_short(plan, entry, inputs.max_clip_s))
    return kept, todo


def _longer_if_short(plan: ShotPlan, entry: ShotVisual | None, max_s: float | None) -> ShotPlan:
    """`plan`, asking a second more than last time if the last clip fell short of the shot."""
    if entry is None or entry.spec.duration_s >= plan.fitted_s - LENGTH_TOLERANCE_S:
        return plan
    longer = entry.requested_s + 1
    if max_s is not None:
        longer = min(longer, float(math.floor(max_s)))
    return replace(plan, requested_s=max(plan.requested_s, longer))


async def _make(ctx: StageContext, plans: list[ShotPlan], seed: int | None) -> dict[str, Made1]:
    """Keyframes for `plans`, then their clips, each phase fanned out; then each clip's spec."""
    semaphores = ProviderSemaphores(ctx.registry)
    stills, keyframes = await _keyframes(ctx, plans, seed, semaphores)
    clips = {
        plan.shot.id: VideoRequest(
            model_key=VIDEO_MODEL_KEY,
            prompt=clip_prompt(plan.shot),
            duration_s=plan.requested_s,
            keyframe=keyframes[stills[plan.shot.id]].path,
            production_id=ctx.production.id,
        )
        for plan in plans
    }
    videos = await fan_out(
        list(clips.values()), ctx.providers.video.generate, semaphores.for_model(VIDEO_MODEL_KEY)
    )
    paths = [media.path for media in videos.values()]
    specs = await fan_out(paths, probe_clip, asyncio.Semaphore(PROBES_AT_ONCE))
    made: dict[str, Made1] = {}
    for plan in plans:
        still, video = stills[plan.shot.id], clips[plan.shot.id]
        clip = videos[video]
        made[plan.shot.id] = _entry(
            plan.shot.id,
            still=still,
            video=video,
            keyframe=keyframes[still],
            clip=clip,
            spec=specs[clip.path],
        )
    return made


async def _keyframes(
    ctx: StageContext, plans: list[ShotPlan], seed: int | None, semaphores: ProviderSemaphores
) -> tuple[dict[str, ImageRequest], Mapping[ImageRequest, GeneratedMedia]]:
    """Each shot's keyframe request, and the still made for each distinct request."""
    width, height = KEYFRAME_SIZE
    stills = {
        plan.shot.id: ImageRequest(
            model_key=IMAGE_MODEL_KEY,
            prompt=keyframe_prompt(plan.shot, plan.style),
            width=width,
            height=height,
            seed=seed,
            production_id=ctx.production.id,
        )
        for plan in plans
    }
    made = await fan_out(
        list(stills.values()), ctx.providers.image.generate, semaphores.for_model(IMAGE_MODEL_KEY)
    )
    return stills, made


def _entry(  # noqa: PLR0913  (one shot's two requests, their two files and the measured spec)
    shot_id: str,
    *,
    still: ImageRequest,
    video: VideoRequest,
    keyframe: GeneratedMedia,
    clip: GeneratedMedia,
    spec: ClipSpec,
) -> Made1:
    """The artifact entry for one shot, and its two files under their library names."""
    still_name = f"images/kf-{shot_id}-{keyframe.sha256[:8]}{image_suffix(keyframe.path)}"
    clip_name = f"video/{shot_id}-{clip.sha256[:8]}.mp4"
    entry = ShotVisual(
        id=shot_id,
        keyframe=FileRef(path=still_name, sha256=keyframe.sha256),
        keyframe_seed=still.seed,
        clip=FileRef(path=clip_name, sha256=clip.sha256),
        requested_s=video.duration_s,
        spec=spec,
    )
    files = (
        NamedMedia(still_name, keyframe, IMAGE_MODEL_KEY, prompt=still.prompt),
        NamedMedia(clip_name, clip, VIDEO_MODEL_KEY, prompt=video.prompt),
    )
    return entry, files


STAGE = StageSpec(name=NAME, output=Visuals, inputs=inputs, run=run, gate=gate)
