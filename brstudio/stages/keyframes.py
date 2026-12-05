"""Stage 7a, keyframes: one still per storyboard shot, in the production's look.

Each still is asked of the look's image model with the look's reference images, its prompt
opening with the look's lead-in (#139). Stills are fanned out under the provider's concurrency
cap, with equal requests sent once (`fanout`). The stills are their own artifact, saved before
narration, so `br run --stop-after keyframes` stops on them and a rerun makes the clips from
the saved stills without paying for them again (ADR 0019, ADR 0032). The gate is the schema and
a still for every shot; keyframe QC arrives with #124. An image model without a seed field
makes the seed a take number: it changes the request, not the body (ADR 0027).
"""

from dataclasses import dataclass

from brstudio.contracts.base import FileRef
from brstudio.contracts.gate import GateResult
from brstudio.contracts.keyframes import Keyframes, ShotKeyframe
from brstudio.contracts.storyboard import Shot, Storyboard
from brstudio.stages.base import Made, NamedMedia, StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.stills import StillSpec, make_stills, named_still, still_request, still_spec

NAME = "keyframes"


@dataclass(frozen=True, slots=True)
class KeyframesInputs:
    """Every storyboard shot in screen order, and how their stills are asked for."""

    shots: tuple[Shot, ...]
    spec: StillSpec


def inputs(ctx: StageContext, upstream: Upstream) -> KeyframesInputs:
    """The storyboard's shots, and the look they're made in."""
    board = upstream.require(Storyboard)
    return KeyframesInputs(shots=board.shots, spec=still_spec(ctx, board))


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
    artifact = Keyframes(
        schema_version="1.1", look=spec.look_name, references=(), shots=tuple(entries)
    )
    return Made(artifact, tuple(media))


STAGE = StageSpec(name=NAME, output=Keyframes, inputs=inputs, run=run, gate=gate)
