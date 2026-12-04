"""Stage 7a, keyframes: one still per storyboard shot, in the production's look.

Each still is asked of the look's image model with the look's reference images, its prompt
opening with the look's lead-in (#139). Stills are fanned out under the provider's concurrency
cap, with equal requests sent once (`fanout`). The stills are their own artifact, saved before
narration, so `br run --stop-after keyframes` stops on them and a rerun makes the clips from
the saved stills without paying for them again (ADR 0019, ADR 0032). The gate is the schema and
a still for every shot; keyframe QC arrives with #124. An image model without a seed field
makes the seed a take number: it changes the request, not the body (ADR 0027).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from brstudio.contracts.base import FileRef
from brstudio.contracts.brand import FilmLook
from brstudio.contracts.gate import GateResult
from brstudio.contracts.keyframes import Keyframes, ShotKeyframe
from brstudio.contracts.storyboard import Shot, Storyboard
from brstudio.errors import StageInputError
from brstudio.media.image import image_suffix
from brstudio.providers.base import GeneratedMedia, ImageRequest
from brstudio.stages.base import Made, NamedMedia, StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.fanout import ProviderSemaphores, fan_out
from brstudio.stages.shot_prompts import keyframe_prompt

NAME = "keyframes"
# The master's frame, the smallest keyframe asked for. The still may come back larger (2k on the
# shipped model); the clip model takes its shape, and gate 8 checks the clip, not the still.
KEYFRAME_SIZE = (1920, 1080)


@dataclass(frozen=True, slots=True)
class StillSpec:
    """How a production's stills are asked for: its look, the film's style and the references."""

    look_name: str
    look: FilmLook
    style: str  # the storyboard's style, which is the look's (storyboard.with_look)
    references: tuple[Path, ...]  # the look's reference images, resolved against the brand folder


@dataclass(frozen=True, slots=True)
class KeyframesInputs:
    """Every storyboard shot in screen order, and how their stills are asked for."""

    shots: tuple[Shot, ...]
    spec: StillSpec


def still_spec(ctx: StageContext, board: Storyboard) -> StillSpec:
    """The production's look and its reference images, each checked to exist before any call."""
    look = ctx.look
    references = tuple(ctx.brand_dir / relative for relative in look.references)
    missing = [str(path) for path in references if not path.is_file()]
    if missing:
        raise StageInputError(
            f"the {ctx.look_name} look's reference images are missing: {', '.join(missing)}. "
            "Run: uv run br brand check"
        )
    return StillSpec(ctx.look_name, look, board.style, references)


def inputs(ctx: StageContext, upstream: Upstream) -> KeyframesInputs:
    """The storyboard's shots, and the look they're made in."""
    board = upstream.require(Storyboard)
    return KeyframesInputs(shots=board.shots, spec=still_spec(ctx, board))


def still_request(ctx: StageContext, shot: Shot, spec: StillSpec, seed: int | None) -> ImageRequest:
    """One shot's still: the look's image model and references, and the full keyframe prompt."""
    width, height = KEYFRAME_SIZE
    return ImageRequest(
        model_key=spec.look.image_model,
        prompt=keyframe_prompt(shot, lead_in=spec.look.lead_in, style=spec.style),
        width=width,
        height=height,
        seed=seed,
        production_id=ctx.production.id,
        references=spec.references,
    )


async def make_stills(
    ctx: StageContext, requests: Mapping[str, ImageRequest], model_key: str
) -> Mapping[ImageRequest, GeneratedMedia]:
    """The still made for each distinct request, fanned out under the provider's cap."""
    semaphore = ProviderSemaphores(ctx.registry).for_model(model_key)
    return await fan_out(list(requests.values()), ctx.providers.image.generate, semaphore)


def still_name(shot_id: str, still: GeneratedMedia) -> str:
    """Where a shot's still goes in the production folder."""
    return f"images/kf-{shot_id}-{still.sha256[:8]}{image_suffix(still.path)}"


def named_still(shot_id: str, request: ImageRequest, still: GeneratedMedia) -> NamedMedia:
    """A shot's still under its library name, with the model and prompt that made it."""
    return NamedMedia(still_name(shot_id, still), still, request.model_key, prompt=request.prompt)


# --- the stage -----------------------------------------------------------------------


async def gate(ctx: StageContext, artifact: Keyframes) -> GateResult:
    """Gate v0: the schema, and a still for every storyboard shot in order. No critic (#124)."""
    schema = schema_gate(artifact)
    if not schema.passed:
        return schema
    board = ctx.upstream.require(Storyboard)
    wanted, made = [s.id for s in board.shots], [s.id for s in artifact.shots]
    feedback = () if made == wanted else ("The stills aren't the storyboard's shots in order.",)
    return GateResult(
        schema_version="1.0",
        passed=not feedback,
        scores={**schema.scores, "shots_with_a_still": len(set(made) & set(wanted)) / len(wanted)},
        feedback=feedback,
        escalate=False,
    )


async def run(ctx: StageContext, inputs: KeyframesInputs) -> Made[Keyframes]:
    """Make every shot's still; a retry asks each for a new take (the attempt as its seed)."""
    seed = ctx.attempt if ctx.attempt > 1 else None
    spec = inputs.spec
    requests = {shot.id: still_request(ctx, shot, spec, seed) for shot in inputs.shots}
    stills = await make_stills(ctx, requests, spec.look.image_model)
    entries: list[ShotKeyframe] = []
    media: list[NamedMedia] = []
    for shot in inputs.shots:
        request = requests[shot.id]
        named = named_still(shot.id, request, stills[request])
        entries.append(
            ShotKeyframe(
                id=shot.id,
                keyframe=FileRef(path=named.name, sha256=named.media.sha256),
                seed=seed,
            )
        )
        media.append(named)
    ctx.log.info("keyframes.made", shots=len(entries), look=spec.look_name, seed=seed)
    artifact = Keyframes(schema_version="1.0", look=spec.look_name, shots=tuple(entries))
    return Made(artifact, tuple(media))


STAGE = StageSpec(name=NAME, output=Keyframes, inputs=inputs, run=run, gate=gate)
