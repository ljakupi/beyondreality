"""Stage 8, visuals v0: a keyframe per shot, then a clip animated from it.

Every shot is an image-to-video clip on one model until tiers arrive (M7). Keyframes are made
first, then clips, each phase fanned out under the provider's concurrency cap with equal
requests sent once (`fanout`). A clip is asked for the shot's fitted time on screen (from the
narration) plus a handle for a crossfade (ADR 0009), within the video model's clip limits.
`run` reads every clip's spec with FFprobe into the artifact, so the gate is a pure check of
size, aspect, frame rate and length. A retry redoes only the shots with problems, with a new
keyframe seed (the video endpoint takes no seed), and keeps the others' files.
"""

import asyncio
import math
from dataclasses import dataclass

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
from brstudio.stages.fanout import ProviderLimits, fan_out
from brstudio.stages.visual_checks import SpecLimits, find_problems, spec_limits

NAME = "visuals"
# Registry keys from models.yaml (red line 8).
IMAGE_MODEL_KEY = "higgsfield_image"
VIDEO_MODEL_KEY = "higgsfield_video"
KEYFRAME_SIZE = (1920, 1080)  # the master's frame; Soul makes up to 1080p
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
    """One shot to make: its storyboard entry and its fitted time on screen."""

    shot: Shot
    fitted_s: float


@dataclass(frozen=True, slots=True)
class VisualsInputs:
    """Every shot in screen order with its fitted length, and the clip lengths the model makes."""

    plans: tuple[ShotPlan, ...]
    min_clip_s: float | None
    max_clip_s: float | None
    limits: SpecLimits


def inputs(ctx: StageContext, upstream: Upstream) -> VisualsInputs:
    """The narration's fitted shots, joined to the storyboard's, and the model's clip limits."""
    board = upstream.require(Storyboard)
    narration = upstream.require(Narration)
    shots = {shot.id: shot for shot in board.shots}
    missing = [timing.id for timing in narration.shots if timing.id not in shots]
    if missing:
        raise StageInputError(f"the narration fits shots the storyboard lacks: {missing}")
    model = ctx.registry.get(VIDEO_MODEL_KEY).limits
    return VisualsInputs(
        plans=tuple(ShotPlan(shots[t.id], t.duration_s) for t in narration.shots),
        min_clip_s=model.min_clip_s,
        max_clip_s=model.max_clip_s,
        limits=spec_limits(ctx),
    )


def clip_length(fitted_s: float, min_s: float | None, max_s: float | None) -> float:
    """Whole seconds covering the shot plus its handle, within the model's limits.

    A shot longer than the model's longest clip gets the longest clip; the gate then escalates.
    """
    want = math.ceil(round(fitted_s + HANDLE_S, 6))
    if min_s is not None:
        want = max(want, math.ceil(min_s))
    if max_s is not None:
        want = min(want, math.floor(max_s))
    return float(want)


def keyframe_prompt(shot: Shot) -> str:
    """What the still shows, with the shot's mood and light."""
    return f"{shot.prompt.strip()} Atmosphere: {shot.atmosphere.strip()}."


def clip_prompt(shot: Shot) -> str:
    """What the clip shows, with how the camera moves."""
    return f"{shot.prompt.strip()} Camera: {CAMERA[shot.camera_move]}."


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


async def run(ctx: StageContext, inputs: VisualsInputs) -> Made[Visuals]:
    """Make each shot's keyframe and clip; on a retry, only the shots with problems."""
    kept = _kept_shots(ctx, inputs)
    seed = ctx.attempt if ctx.previous is not None else None
    todo = [plan for plan in inputs.plans if plan.shot.id not in kept]
    made = await _make(ctx, inputs, todo, seed) if todo else {}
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


type Made1 = tuple[ShotVisual, tuple[NamedMedia, ...]]


def _kept_shots(ctx: StageContext, inputs: VisualsInputs) -> dict[str, Made1]:
    """On a retry, the previous attempt's shots without problems, with their files."""
    previous = ctx.previous_as(Visuals) if ctx.attempt > 1 else None
    if previous is None:
        return {}
    narration = ctx.upstream.require(Narration)
    failing = {p.shot_id for p in find_problems(previous, narration, inputs.limits)}
    if None in failing:  # a problem of the whole set: redo every shot
        return {}
    files = {named.name: named for named in ctx.previous_media}
    kept: dict[str, Made1] = {}
    for entry in previous.shots:
        keyframe, clip = files.get(entry.keyframe.path), files.get(entry.clip.path)
        if entry.id not in failing and keyframe is not None and clip is not None:
            kept[entry.id] = (entry, (keyframe, clip))
    return kept


async def _make(
    ctx: StageContext, inputs: VisualsInputs, plans: list[ShotPlan], seed: int | None
) -> dict[str, Made1]:
    """Keyframes for `plans`, then their clips, each phase fanned out; then each clip's spec."""
    limits = ProviderLimits(ctx.registry)
    width, height = KEYFRAME_SIZE
    stills = {
        plan.shot.id: ImageRequest(
            model_key=IMAGE_MODEL_KEY,
            prompt=keyframe_prompt(plan.shot),
            width=width,
            height=height,
            seed=seed,
            production_id=ctx.production.id,
        )
        for plan in plans
    }
    keyframes = await fan_out(
        list(stills.values()), ctx.providers.image.generate, limits.for_model(IMAGE_MODEL_KEY)
    )
    clips = {
        plan.shot.id: VideoRequest(
            model_key=VIDEO_MODEL_KEY,
            prompt=clip_prompt(plan.shot),
            duration_s=clip_length(plan.fitted_s, inputs.min_clip_s, inputs.max_clip_s),
            keyframe=keyframes[stills[plan.shot.id]].path,
            production_id=ctx.production.id,
        )
        for plan in plans
    }
    videos = await fan_out(
        list(clips.values()), ctx.providers.video.generate, limits.for_model(VIDEO_MODEL_KEY)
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
