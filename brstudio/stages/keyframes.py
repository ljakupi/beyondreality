"""Stage 7a, keyframes: one still per storyboard shot, in the production's look.

Each still is asked of the look's image model with the look's reference images, its prompt
opening with the look's lead-in (#139). Stills are fanned out under the provider's concurrency
cap, with equal requests sent once (`fanout`). The stills are their own artifact, saved before
narration, so `br run --stop-after keyframes` stops on them and a rerun makes the clips from
the saved stills without paying for them again (ADR 0019, ADR 0032). The gate is the schema and
a still for every shot; keyframe QC arrives with #124. An image model without a seed field
makes the seed a take number: it changes the request, not the body (ADR 0027).

When the look's image model takes reference images, each subject two or more shots show gets a
reference still first, made from its visual note; every shot that lists it is then sent that
still, so the subject looks the same in each (#158). The references are saved in the artifact,
so a retake or a visuals retry sends the same ones.
"""

from dataclasses import dataclass, replace

from brstudio.contracts.base import FileRef
from brstudio.contracts.gate import GateResult
from brstudio.contracts.keyframes import Keyframes, ShotKeyframe, SubjectReference
from brstudio.contracts.storyboard import Shot, Storyboard, VisualNote
from brstudio.stages.base import Made, NamedMedia, StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.stills import (
    StillSpec,
    make_stills,
    named_reference,
    named_still,
    reference_request,
    still_request,
    still_spec,
    subjects_to_reference,
)

NAME = "keyframes"


@dataclass(frozen=True, slots=True)
class KeyframesInputs:
    """Every storyboard shot in screen order, how their stills are asked for, and the
    recurring subjects to make a reference still of first."""

    shots: tuple[Shot, ...]
    spec: StillSpec
    subjects: tuple[VisualNote, ...] = ()


def inputs(ctx: StageContext, upstream: Upstream) -> KeyframesInputs:
    """The storyboard's shots, the look they're made in and its recurring subjects."""
    board = upstream.require(Storyboard)
    spec = still_spec(ctx, board)
    return KeyframesInputs(board.shots, spec, subjects_to_reference(spec, board))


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
    """Make the subject references, then every shot's still with them; a retry asks each for a
    new take (the attempt as its seed)."""
    seed = ctx.attempt if ctx.attempt > 1 else None
    references, reference_media, spec = await _references(ctx, inputs, seed)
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
    ctx.log.info(
        "keyframes.made",
        shots=len(entries),
        references=len(references),
        look=spec.look_name,
        seed=seed,
    )
    artifact = Keyframes(
        schema_version="1.1", look=spec.look_name, references=references, shots=tuple(entries)
    )
    return Made(artifact, (*reference_media, *media))


async def _references(
    ctx: StageContext, inputs: KeyframesInputs, seed: int | None
) -> tuple[tuple[SubjectReference, ...], tuple[NamedMedia, ...], StillSpec]:
    """Each recurring subject's reference still, its file, and the spec that sends it."""
    spec = inputs.spec
    if not inputs.subjects:
        return (), (), spec
    requests = {note.subject: reference_request(ctx, note, spec, seed) for note in inputs.subjects}
    stills = await make_stills(ctx, requests, spec.look.image_model)
    named = {
        subject: named_reference(subject, request, stills[request])
        for subject, request in requests.items()
    }
    references = tuple(
        SubjectReference(
            subject=subject, still=FileRef(path=n.name, sha256=n.media.sha256), seed=seed
        )
        for subject, n in named.items()
    )
    sent = tuple((subject, n.media.path) for subject, n in named.items())
    return references, tuple(named.values()), replace(spec, subjects=sent)


STAGE = StageSpec(name=NAME, output=Keyframes, inputs=inputs, run=run, gate=gate)
