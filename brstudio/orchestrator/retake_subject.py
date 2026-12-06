"""`br retake <slug> --subject NAME`: redo a recurring subject's reference still, and the still
of every shot that shows it, before any clip is made (#162).

The keyframes stage makes one reference still per recurring subject and sends it with every
shot that lists the subject (#158, ADR 0035). When that reference comes out wrong, its shots
copy the mistake, so both are redone together: a new take of the reference (optionally with
notes added to its prompt, for this take only), then a new take of each shot that lists the
subject, sent the new reference. The result is one new keyframes version with that reference
and those shots replaced, which the next `br run` reuses (ADR 0019). Refused, like a shot
retake, once a stage after keyframes is saved.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from brstudio.config.models import ModelRegistry
from brstudio.contracts.base import FileRef
from brstudio.contracts.keyframes import Keyframes, ShotKeyframe, SubjectReference
from brstudio.contracts.storyboard import Storyboard, VisualNote
from brstudio.db.models import Production
from brstudio.errors import RetakeRefusedError
from brstudio.orchestrator.retake import (
    as_sentence,
    check_notes,
    keyframes_context,
    load_saved,
    shot_takes,
)
from brstudio.orchestrator.runner import RunSetup
from brstudio.orchestrator.tryout import made_by
from brstudio.providers.base import ImageRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.estimates import CallPlan, Capability, Estimators, PlannedCall
from brstudio.providers.ledger import CostLedger, LedgerSummary
from brstudio.stages.base import NamedMedia
from brstudio.stages.stills import (
    StillSpec,
    make_stills,
    named_reference,
    named_still,
    reference_request,
    shots_sent,
    still_request,
    still_spec,
)
from brstudio.store.artifacts import ArtifactStore
from brstudio.store.assets import AssetStore


@dataclass(frozen=True, slots=True)
class SubjectRetakePlan:
    """The reference still to redo, and the shots that are sent it, each with its new take.

    `priced` holds each shot's request as it would be sent with the old reference, for the
    estimate: the real request names the new reference still, which doesn't exist until the
    reference is made. The new takes keep both off the cache, so they cost the same."""

    production: Production
    storyboard: Storyboard
    keyframes: Keyframes
    subject: str
    reference: ImageRequest
    reference_seed: int
    seeds: Mapping[str, int]  # each shot that shows the subject, in screen order
    priced: Mapping[str, ImageRequest]


@dataclass(frozen=True, slots=True)
class SubjectRetakeResult:
    """What a subject retake saved: the new keyframes version, the reference's and each shot's
    new file, and the ledger around it."""

    production: Production
    keyframes_version: int
    reference: FileRef
    files: Mapping[str, FileRef]  # each retaken shot's new still, library-relative
    before: LedgerSummary
    after: LedgerSummary


async def plan_subject_retake(
    setup: RunSetup,
    slug: str,
    subject: str,
    *,
    seed: int | None = None,
    notes: Sequence[str] = (),
) -> SubjectRetakePlan:
    """The reference still and shot stills a retake of `subject` would make, or
    RetakeRefusedError, before any call. `notes` are added to the reference's prompt."""
    check_notes(notes)
    stored = await load_saved(setup, slug)
    board, keyframes = stored.storyboard, stored.keyframes
    saved = _saved_reference(slug, keyframes, subject)
    note = next((n for n in board.visual_notes if n.subject == saved.subject), None)
    if note is None:
        raise RetakeRefusedError(
            f"the newest storyboard has no visual note for {subject!r}, so its reference "
            "still can't be made again"
        )
    ctx = keyframes_context(setup, stored.production)
    spec = still_spec(ctx, board, keyframes.references)
    reference_seed = seed if seed is not None else _reference_take(stored.history, subject) + 1
    reference = reference_request(ctx, _with_notes(note, notes), spec, reference_seed)
    showing = shots_sent(board, spec, subject)
    taken = shot_takes(stored.history)
    seeds = {shot_id: taken[shot_id] + 1 for shot_id in showing}
    shots = {shot.id: shot for shot in board.shots}
    priced = {
        shot_id: still_request(ctx, shots[shot_id], spec, seeds[shot_id]) for shot_id in showing
    }
    return SubjectRetakePlan(
        stored.production, board, keyframes, subject, reference, reference_seed, seeds, priced
    )


def _saved_reference(slug: str, keyframes: Keyframes, subject: str) -> SubjectReference:
    """The saved reference still of `subject`, or a refusal naming the subjects that have one."""
    for saved in keyframes.references:
        if saved.subject == subject:
            return saved
    if not keyframes.references:
        raise RetakeRefusedError(
            f"{slug!r} has no subject reference stills; retake its shots instead: "
            "br retake <slug> <shot>…"
        )
    named = ", ".join(repr(saved.subject) for saved in keyframes.references)
    raise RetakeRefusedError(f"no reference still for {subject!r}; these have one: {named}")


def _reference_take(history: Sequence[Keyframes], subject: str) -> int:
    """The highest take `subject`'s reference has had in any saved version (the first is 1)."""
    seeds = [
        saved.seed or 1
        for version in history
        for saved in version.references
        if saved.subject == subject
    ]
    return max(seeds, default=1)


def _with_notes(note: VisualNote, notes: Sequence[str]) -> VisualNote:
    """`note` with `notes` added to its appearance, each ending its sentence, for this take."""
    if not notes:
        return note
    appearance = " ".join(as_sentence(text) for text in (note.appearance, *notes))
    # The reference prompt ends the appearance with a full stop of its own (`sentence`), so a
    # closing "!", "?" or ellipsis is dropped here rather than doubled into "!.".
    appearance = appearance.rstrip(_OTHER_ENDS)
    return note.model_copy(update={"appearance": appearance})


_OTHER_ENDS = "!?" + chr(0x2026)


def estimate_subject_retake(
    registry: ModelRegistry, cache: ResponseCache, plan: SubjectRetakePlan
) -> tuple[PlannedCall, ...]:
    """What the reference still and each shot's still would cost. Raises the typed error the
    real adapter would raise for a request it refuses (`priced.REFUSALS`)."""
    estimators, calls = Estimators(registry), CallPlan()
    requests = (plan.reference, *plan.priced.values())
    return tuple(calls.add(Capability.IMAGE, estimators.image(r), cache) for r in requests)


async def run_subject_retake(setup: RunSetup, plan: SubjectRetakePlan) -> SubjectRetakeResult:
    """Make the reference still, then each shot's still with it, then save the new keyframes
    version and register the files at once."""
    production = plan.production
    ctx = keyframes_context(setup, production)
    model = plan.reference.model_key
    async with setup.sessions() as session:
        before = await CostLedger(session).summary(production.id)
    made = await make_stills(ctx, {plan.subject: plan.reference}, model)
    reference = named_reference(plan.subject, plan.reference, made[plan.reference])
    spec = _spec_with(still_spec(ctx, plan.storyboard, plan.keyframes.references), plan, reference)
    shots = {shot.id: shot for shot in plan.storyboard.shots}
    requests = {
        shot_id: still_request(ctx, shots[shot_id], spec, seed)
        for shot_id, seed in plan.seeds.items()
    }
    stills = await make_stills(ctx, requests, model)
    named = {sid: named_still(sid, r, stills[r]) for sid, r in requests.items()}
    keyframes = _new_keyframes(plan, reference, named)
    async with setup.sessions() as session:
        assets = AssetStore(session, setup.library_root)
        for n in (reference, *named.values()):
            maker = made_by(setup.registry, n.model_key, n.media, n.prompt or "")
            await assets.register(production, n.media, n.name, maker)
        version = await ArtifactStore(session, setup.library_root).save(production, keyframes)
        await session.commit()
        after = await CostLedger(session).summary(production.id)
    ctx.log.info("retake.subject_made", subject=plan.subject, shots=list(named))
    return SubjectRetakeResult(
        production,
        version.version,
        _ref(reference),
        {s: _ref(n) for s, n in named.items()},
        before,
        after,
    )


def _spec_with(spec: StillSpec, plan: SubjectRetakePlan, reference: NamedMedia) -> StillSpec:
    """`spec` sending the saved subject references, `plan.subject`'s replaced by the new one."""
    subjects = tuple(
        (subject, reference.media.path if subject == plan.subject else path)
        for subject, path in spec.subjects
    )
    return replace(spec, subjects=subjects)


def _new_keyframes(
    plan: SubjectRetakePlan, reference: NamedMedia, named: Mapping[str, NamedMedia]
) -> Keyframes:
    """The saved stills with `plan.subject`'s reference and the retaken shots replaced."""
    references = tuple(
        SubjectReference(subject=ref.subject, still=_ref(reference), seed=plan.reference_seed)
        if ref.subject == plan.subject
        else ref
        for ref in plan.keyframes.references
    )
    shots = tuple(
        ShotKeyframe(id=entry.id, keyframe=_ref(named[entry.id]), seed=plan.seeds[entry.id])
        if entry.id in named
        else entry
        for entry in plan.keyframes.shots
    )
    return plan.keyframes.model_copy(update={"references": references, "shots": shots})


def _ref(named: NamedMedia) -> FileRef:
    """Where `named` is saved in the production folder, with its hash."""
    return FileRef(path=named.name, sha256=named.media.sha256)
