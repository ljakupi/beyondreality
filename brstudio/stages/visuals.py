"""Stage 8, visuals v0: each shot's still, saved by the keyframes stage, animated into a clip.

Every shot is an image-to-video clip on the look's video model until tiers arrive (M7). Clips
are fanned out under the provider's concurrency cap with equal requests sent once (`fanout`). A
clip is asked for the shot's fitted time on screen (from the narration) plus a handle for a
crossfade (ADR 0009), within the video model's clip limits. `run` reads every clip's spec with
FFprobe into the artifact, so the gate is a pure check of size, aspect, frame rate and length.

The first attempt animates the saved stills, so it makes no image calls (#139, ADR 0032). A
retry redoes only the shots with problems, from a new still (a new seed), because the video
endpoints take no seed: the same still would bring back the cached clip. It keeps the others'
files. A new still is sent the saved subject references, as the keyframes stage sent them (#158).
"""

import asyncio
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from brstudio.contracts.base import FileRef
from brstudio.contracts.gate import GateResult
from brstudio.contracts.keyframes import Keyframes
from brstudio.contracts.narration import Narration
from brstudio.contracts.storyboard import Shot, Storyboard
from brstudio.contracts.visuals import ClipSpec, ShotVisual, Visuals
from brstudio.errors import StageInputError
from brstudio.media.video import probe_clip
from brstudio.providers.base import GeneratedMedia, ImageRequest, VideoRequest
from brstudio.stages.base import Made, NamedMedia, StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.fanout import ProviderSemaphores, fan_out
from brstudio.stages.shot_prompts import clip_prompt
from brstudio.stages.stills import StillSpec, make_stills, named_still, still_request, still_spec
from brstudio.stages.visual_checks import (
    LENGTH_TOLERANCE_S,
    SpecLimits,
    find_problems,
    spec_limits,
)

NAME = "visuals"
# Source asked for beyond the shot's time on screen, so the edit has room for a crossfade
# centred on the cut (ADR 0009). The video model rounds up to whole seconds anyway.
HANDLE_S = 0.5
PROBES_AT_ONCE = 4  # FFprobe runs locally and briefly


@dataclass(frozen=True, slots=True)
class ShotPlan:
    """One shot to make: its storyboard entry, its saved still, its fitted time on screen and
    the clip to ask for."""

    shot: Shot
    keyframe: FileRef
    keyframe_seed: int | None
    fitted_s: float
    requested_s: float


@dataclass(frozen=True, slots=True)
class VisualsInputs:
    """Every shot in screen order with its plan, the look's video model, its longest clip, the
    spec limits, the production folder the stills are in, and how a retake's still is asked."""

    plans: tuple[ShotPlan, ...]
    video_model: str
    max_clip_s: float | None
    limits: SpecLimits
    folder: Path
    stills: StillSpec


def inputs(ctx: StageContext, upstream: Upstream) -> VisualsInputs:
    """The narration's fitted shots, joined to the storyboard's and their saved stills, with the
    clip to ask for each.

    A shot on screen longer than the video model's longest clip is refused here, before any
    call is paid for: no clip can fill it, so the storyboard has to split it (ADR 0021).
    """
    board = upstream.require(Storyboard)
    narration = upstream.require(Narration)
    keyframes = upstream.require(Keyframes)
    stills = {entry.id: entry for entry in keyframes.shots}
    shots = {shot.id: shot for shot in board.shots}
    missing = [t.id for t in narration.shots if t.id not in shots or t.id not in stills]
    if missing:
        raise StageInputError(
            f"the narration fits shots without a storyboard shot or still: {missing}"
        )
    video_model = ctx.look.video_model
    model = ctx.registry.get(video_model).limits
    longest = math.floor(model.max_clip_s) if model.max_clip_s is not None else None
    too_long = [t for t in narration.shots if longest is not None and t.duration_s > longest]
    if too_long:
        named = ", ".join(f"{t.id} ({t.duration_s:.2f} s)" for t in too_long)
        raise StageInputError(
            f"shots on screen longer than the {longest} s clip the video model can make (whole "
            f"seconds): {named}. Split them in the storyboard."
        )
    plans = tuple(
        ShotPlan(
            shots[t.id],
            stills[t.id].keyframe,
            stills[t.id].seed,
            t.duration_s,
            clip_length(t.duration_s, model.min_clip_s, model.max_clip_s),
        )
        for t in narration.shots
    )
    return VisualsInputs(
        plans=plans,
        video_model=video_model,
        max_clip_s=model.max_clip_s,
        limits=spec_limits(ctx),
        folder=ctx.production.folder,
        stills=still_spec(ctx, board, keyframes.references),
    )


def clip_length(fitted_s: float, min_s: float | None, max_s: float | None) -> float:
    """Whole seconds covering the shot plus its handle, within the model's limits."""
    want = math.ceil(round(fitted_s + HANDLE_S, 6))
    if min_s is not None:
        want = max(want, math.ceil(min_s))
    if max_s is not None:
        want = min(want, math.floor(max_s))
    return float(want)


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
    """Animate each shot's still; on a retry, only the shots with problems, from a new still."""
    previous = ctx.previous_as(Visuals) if ctx.attempt > 1 else None
    kept, todo = _split(ctx, inputs, previous)
    retake = ctx.attempt if previous is not None else None
    made = await _make(ctx, inputs, todo, retake) if todo else {}
    entries: list[ShotVisual] = []
    media: list[NamedMedia] = []
    for plan in inputs.plans:
        entry, files = kept.get(plan.shot.id) or made[plan.shot.id]
        entries.append(entry)
        media.extend(files)
    ctx.log.info(
        "visuals.made", shots=len(entries), regenerated=[p.shot.id for p in todo], retake=retake
    )
    return Made(Visuals(schema_version="1.0", shots=tuple(entries)), tuple(media))


def _split(
    ctx: StageContext, inputs: VisualsInputs, previous: Visuals | None
) -> tuple[dict[str, Made1], list[ShotPlan]]:
    """The shots to keep from the previous attempt (with their files), and the ones to make.

    On a first attempt every shot is made. On a retry a shot is kept unless the gate found a
    problem with it, or its clip wasn't handed over. A clip that came back shorter than its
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
            clip = files.get(entry.clip.path)
            if clip is not None:
                # A still a retry made is handed over too; a saved one is already registered.
                still = files.get(entry.keyframe.path)
                kept[entry.id] = (entry, (clip,) if still is None else (still, clip))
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


@dataclass(frozen=True, slots=True)
class _Still:
    """The still a shot's clip starts from: the saved one, or a retry's new take."""

    path: Path
    ref: FileRef
    seed: int | None
    named: NamedMedia | None  # a new take's file, to register; None for the saved still


async def _make(
    ctx: StageContext, inputs: VisualsInputs, plans: list[ShotPlan], retake: int | None
) -> dict[str, Made1]:
    """Each plan's still (saved, or a new take on a retry), then its clip; then each spec."""
    stills = await _stills(ctx, inputs, plans, retake)
    clips = {
        plan.shot.id: VideoRequest(
            model_key=inputs.video_model,
            prompt=clip_prompt(plan.shot),
            duration_s=plan.requested_s,
            keyframe=stills[plan.shot.id].path,
            production_id=ctx.production.id,
        )
        for plan in plans
    }
    semaphore = ProviderSemaphores(ctx.registry).for_model(inputs.video_model)
    videos = await fan_out(list(clips.values()), ctx.providers.video.generate, semaphore)
    paths = [media.path for media in videos.values()]
    specs = await fan_out(paths, probe_clip, asyncio.Semaphore(PROBES_AT_ONCE))
    made: dict[str, Made1] = {}
    for plan in plans:
        video = clips[plan.shot.id]
        clip = videos[video]
        made[plan.shot.id] = _entry(plan, stills[plan.shot.id], video, clip, specs[clip.path])
    return made


async def _stills(
    ctx: StageContext, inputs: VisualsInputs, plans: list[ShotPlan], retake: int | None
) -> dict[str, _Still]:
    """The saved still for each plan; on a retry (`retake`, the attempt), a new take of it."""
    if retake is None:
        return {
            p.shot.id: _Still(inputs.folder / p.keyframe.path, p.keyframe, p.keyframe_seed, None)
            for p in plans
        }
    spec = inputs.stills
    seeds = {p.shot.id: retake_seed(p.keyframe_seed, retake) for p in plans}
    requests = {p.shot.id: still_request(ctx, p.shot, spec, seeds[p.shot.id]) for p in plans}
    made: Mapping[ImageRequest, GeneratedMedia] = await make_stills(
        ctx, requests, spec.look.image_model
    )
    stills: dict[str, _Still] = {}
    for shot_id, request in requests.items():
        named = named_still(shot_id, request, made[request])
        ref = FileRef(path=named.name, sha256=named.media.sha256)
        stills[shot_id] = _Still(named.media.path, ref, seeds[shot_id], named)
    return stills


def retake_seed(saved: int | None, attempt: int) -> int:
    """A retake's seed, never the saved still's: a keyframes retry saves stills at its attempt
    number, so the attempt alone could ask for the same still, and so the same cached clip."""
    return (saved or 0) + attempt


def _entry(
    plan: ShotPlan, still: _Still, video: VideoRequest, clip: GeneratedMedia, spec: ClipSpec
) -> Made1:
    """The artifact entry for one shot, and its files under their library names."""
    shot_id = plan.shot.id
    clip_name = f"video/{shot_id}-{clip.sha256[:8]}.mp4"
    entry = ShotVisual(
        id=shot_id,
        keyframe=still.ref,
        keyframe_seed=still.seed,
        clip=FileRef(path=clip_name, sha256=clip.sha256),
        requested_s=video.duration_s,
        spec=spec,
    )
    named_clip = NamedMedia(clip_name, clip, video.model_key, prompt=video.prompt)
    files = (named_clip,) if still.named is None else (still.named, named_clip)
    return entry, files


STAGE = StageSpec(name=NAME, output=Visuals, inputs=inputs, run=run, gate=gate)
