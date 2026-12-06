"""`br retake <slug> <shot>…`: redo the stills of named shots before any clip is made (#147).

Stills are reviewed after `br run --stop-after keyframes`. A still that came back wrong is
redone here as a new take (the shot's next seed, which a seedless model hashes as the take,
ADR 0027), from an edited prompt, or with notes added to its prompt (#153). It's made on the
production's look with the keyframes stage's own helpers (`stages/stills.py`), so the model,
references and prompt are the stage's. The result is a new version of the keyframes artifact
with only those shots replaced (and, for an edited or noted prompt, a new storyboard version),
which the next `br run` reuses as the newest of its kind (ADR 0019). A retake is refused once a
stage after keyframes is saved, since that stage was built on the old stills.

A retaken still is sent the production's saved subject references, as the stage sent them, so
a recurring subject keeps its look (#158). The new keyframes version keeps those references.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from pydantic import ValidationError

from brstudio.config.models import ModelRegistry
from brstudio.contracts.base import FileRef, validation_problems
from brstudio.contracts.keyframes import Keyframes, ShotKeyframe
from brstudio.contracts.storyboard import Scene, Shot, Storyboard
from brstudio.db.models import Production
from brstudio.db.productions import find_production
from brstudio.errors import RetakeRefusedError
from brstudio.orchestrator.run import PIPELINE
from brstudio.orchestrator.runner import RunSetup
from brstudio.orchestrator.tryout import made_by
from brstudio.providers.base import ImageRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.estimates import CallPlan, Capability, Estimators, PlannedCall
from brstudio.providers.ledger import CostLedger, LedgerSummary
from brstudio.stages.base import ProductionBrief, StageContext
from brstudio.stages.keyframes import NAME as KEYFRAMES
from brstudio.stages.stills import (
    listed_subjects,
    make_stills,
    named_still,
    still_request,
    still_spec,
)
from brstudio.stages.storyboard import MAX_PROMPT_WORDS, prompt_problems
from brstudio.stages.storyboard import NAME as STORYBOARD
from brstudio.store.artifacts import ArtifactStore
from brstudio.store.assets import AssetStore
from brstudio.store.productions import production_folder

# The kinds made after the stills, which a retake would leave built on the old ones.
LATER_KINDS = tuple(
    stage.output.kind for stage in PIPELINE[[s.name for s in PIPELINE].index(KEYFRAMES) + 1 :]
)


@dataclass(frozen=True, slots=True)
class RetakePlan:
    """The stills to redo: the requests, their seeds, and the storyboard they're made from
    (a new one when a prompt was edited)."""

    production: Production
    storyboard: Storyboard
    storyboard_changed: bool
    keyframes: Keyframes
    requests: Mapping[str, ImageRequest]  # by shot id, in the order asked
    seeds: Mapping[str, int]
    look_references: int  # the look's own reference images, sent before any extra


@dataclass(frozen=True, slots=True)
class RetakeResult:
    """What a retake saved: the new versions, each new still's file, and the ledger around it."""

    production: Production
    keyframes_version: int
    storyboard_version: int | None
    files: Mapping[str, FileRef]  # each retaken shot's new still, library-relative
    before: LedgerSummary
    after: LedgerSummary


async def plan_retake(  # noqa: PLR0913  (the setup, the shots and four retake options)
    setup: RunSetup,
    slug: str,
    shot_ids: Sequence[str],
    *,
    seed: int | None = None,
    prompt: str | None = None,
    notes: Sequence[str] = (),
    references: Sequence[Path] = (),
) -> RetakePlan:
    """The stills `shot_ids` would be redone as, or RetakeRefusedError, before any call.

    `notes` are instructions appended to the shot's own prompt (#153), for this production
    only. `references` are extra images sent after the look's own (a layout to follow, #149),
    so the first is `@image_(n+1)` where the look has n. The saved subject references of the
    subjects a shot lists come after them (#158).
    """
    _check_edits(shot_ids, prompt, notes)
    stored = await load_saved(setup, slug)
    production, board, keyframes = stored.production, stored.storyboard, stored.keyframes
    taken = shot_takes(stored.history)
    known = [shot.id for shot in keyframes.shots]
    for shot_id in shot_ids:
        if shot_id not in known:
            raise RetakeRefusedError(f"no shot {shot_id}; its shots are {', '.join(known)}")
    ctx = keyframes_context(setup, production)
    if notes:
        prompt = _noted_prompt(setup, board, shot_ids[0], notes)
    if prompt is not None:
        board = _with_prompt(setup, board, shot_ids[0], prompt.strip(), ctx)
    shots = {shot.id: shot for shot in board.shots}
    seeds = {shot_id: seed if seed is not None else taken[shot_id] + 1 for shot_id in shot_ids}
    spec = still_spec(ctx, board, keyframes.references)
    if references:
        carried = max(len(listed_subjects(shots[shot_id], spec)) for shot_id in shot_ids)
        saved = tuple(path for _, path in spec.subjects)
        extra = _extra_references(setup, ctx, references, carried, saved)
        spec = replace(spec, references=spec.references + extra)
    requests = {
        shot_id: still_request(ctx, shots[shot_id], spec, seeds[shot_id]) for shot_id in shot_ids
    }
    looks = len(ctx.look.references)
    return RetakePlan(production, board, prompt is not None, keyframes, requests, seeds, looks)


def _check_edits(shot_ids: Sequence[str], prompt: str | None, notes: Sequence[str]) -> None:
    """Refuse an edit that can't apply: both kinds at once, more than one shot, a blank note."""
    if prompt is not None and notes:
        raise RetakeRefusedError(
            "--note adds to the shot's prompt and --prompt-file replaces it: use --note or "
            "--prompt-file, not both"
        )
    edit = "--prompt-file" if prompt is not None else "--note" if notes else None
    if edit is not None and len(shot_ids) != 1:
        raise RetakeRefusedError(f"{edit} edits one shot at a time; name one shot")
    check_notes(notes)


def check_notes(notes: Sequence[str]) -> None:
    """Refuse a blank `--note`."""
    if any(not note.strip() for note in notes):
        raise RetakeRefusedError("a --note is blank; say what to change in the shot")


def _noted_prompt(setup: RunSetup, board: Storyboard, shot_id: str, notes: Sequence[str]) -> str:
    """`shot_id`'s prompt with `notes` appended, each ending its sentence, within the word limit."""
    original = next(shot for shot in board.shots if shot.id == shot_id).prompt
    prompt = " ".join(as_sentence(text) for text in (original, *notes))
    words, limit = len(prompt.split()), _max_words(setup)
    if words > limit:
        raise RetakeRefusedError(
            f"with the notes, {shot_id}'s prompt runs {words} words, {words - limit} over the "
            f"{limit}-word limit; shorten the notes, or rewrite the prompt with --prompt-file"
        )
    return prompt


# Marks that end a sentence, and the closing quotes and brackets that may follow one. The
# typographic ones are built from code points, since they look like plain quotes in source.
_SENTENCE_ENDS = (".", "!", "?", chr(0x2026))
_CLOSERS = "\"')]" + chr(0x201D) + chr(0x2019)


def as_sentence(text: str) -> str:
    """`text` stripped, with a full stop added unless it already ends a sentence (closing quotes
    and brackets after the mark count)."""
    text = text.strip()
    return text if text.rstrip(_CLOSERS).endswith(_SENTENCE_ENDS) else f"{text}."


def _max_words(setup: RunSetup) -> int:
    """The storyboard's word limit for a keyframe prompt (`gates.yaml`)."""
    return int(setup.gates.stage(STORYBOARD).threshold(MAX_PROMPT_WORDS))


def _extra_references(
    setup: RunSetup,
    ctx: StageContext,
    references: Sequence[Path],
    subjects: int,
    saved: Sequence[Path] = (),
) -> tuple[Path, ...]:
    """`references`, once the look's image model takes them all beside the look's own and the
    `subjects` subject references a retaken shot carries, every file exists, and none repeats
    the look's images or the `saved` subject reference stills."""
    look = ctx.look
    most = setup.registry.get(look.image_model).limits.max_images
    if most is None:
        raise RetakeRefusedError(
            f"the {ctx.look_name} look's image model, {look.image_model}, takes no reference images"
        )
    total = len(look.references) + len(references) + subjects
    if total > most:
        plural = "s" if subjects > 1 else ""
        carried = f" and {subjects} subject reference{plural} the shot carries" if subjects else ""
        raise RetakeRefusedError(
            f"{look.image_model} takes at most {most} reference images; with the look's "
            f"{len(look.references)}{carried} that would be {total}"
        )
    missing = [str(path) for path in references if not path.is_file()]
    if missing:
        raise RetakeRefusedError(f"reference images not found: {', '.join(missing)}")
    style = [ctx.brand_dir / relative for relative in look.references]
    every = [path.resolve() for path in (*style, *saved, *references)]
    if len(set(every)) < len(every):
        raise RetakeRefusedError("the same reference image is sent twice; pass each one once")
    return tuple(references)


def unnamed_references(plan: RetakePlan, extra: int) -> list[int]:
    """The numbers of the `extra` references, sent right after the look's own, that no retaken
    still's prompt names (`@image_N`): the image model may ignore those."""
    unnamed: list[int] = []
    first = plan.look_references + 1
    for request in plan.requests.values():
        for number in range(first, first + extra):
            if f"@image_{number}" not in request.prompt and number not in unnamed:
                unnamed.append(number)
    return unnamed


def estimate_retake(
    registry: ModelRegistry, cache: ResponseCache, plan: RetakePlan
) -> tuple[PlannedCall, ...]:
    """What each still would cost, $0 if the response cache holds it. Raises the typed error
    the real adapter would raise for a request it refuses (`priced.REFUSALS`)."""
    estimators, calls = Estimators(registry), CallPlan()
    return tuple(
        calls.add(Capability.IMAGE, estimators.image(request), cache)
        for request in plan.requests.values()
    )


async def run_retake(setup: RunSetup, plan: RetakePlan) -> RetakeResult:
    """Make the planned stills, then save the new versions and register the files at once."""
    production = plan.production
    ctx = keyframes_context(setup, production)
    model = next(iter(plan.requests.values())).model_key
    async with setup.sessions() as session:
        before = await CostLedger(session).summary(production.id)
    made = await make_stills(ctx, plan.requests, model)
    named = {
        shot_id: named_still(shot_id, request, made[request])
        for shot_id, request in plan.requests.items()
    }
    files = {shot_id: FileRef(path=n.name, sha256=n.media.sha256) for shot_id, n in named.items()}
    entries = tuple(
        ShotKeyframe(id=entry.id, keyframe=files[entry.id], seed=plan.seeds[entry.id])
        if entry.id in files
        else entry
        for entry in plan.keyframes.shots
    )
    keyframes = plan.keyframes.model_copy(update={"shots": entries})
    async with setup.sessions() as session:
        assets = AssetStore(session, setup.library_root)
        for n in named.values():
            maker = made_by(setup.registry, n.model_key, n.media, n.prompt or "")
            await assets.register(production, n.media, n.name, maker)
        store = ArtifactStore(session, setup.library_root)
        board_version = None
        if plan.storyboard_changed:
            board_version = (await store.save(production, plan.storyboard)).version
        keyframes_version = (await store.save(production, keyframes)).version
        await session.commit()
        after = await CostLedger(session).summary(production.id)
    ctx.log.info("retake.made", shots=list(files), keyframes_version=keyframes_version)
    return RetakeResult(production, keyframes_version, board_version, files, before, after)


@dataclass(frozen=True, slots=True)
class SavedStills:
    """A production's newest storyboard and stills, and every saved version of its stills."""

    production: Production
    storyboard: Storyboard
    keyframes: Keyframes
    history: tuple[Keyframes, ...]


async def load_saved(setup: RunSetup, slug: str) -> SavedStills:
    """The production, its newest storyboard and stills and their history, or
    RetakeRefusedError when it has none or a later stage is already saved."""
    async with setup.sessions() as session:
        production = await find_production(session, slug)
        if production is None:
            raise RetakeRefusedError(f"no production with slug {slug!r}")
        store = ArtifactStore(session, setup.library_root)
        later = [kind for kind in LATER_KINDS if await store.latest(production, kind) is not None]
        if later:
            raise RetakeRefusedError(
                f"{slug!r} already has {', '.join(later)}, built on the old stills; a retake "
                "only works before the clips. Give the topic another --slug to start over."
            )
        board = await store.load_latest(production, Storyboard)
        keyframes = await store.load_latest(production, Keyframes)
        versions = [r for r in await store.list(production) if r.kind == Keyframes.kind]
        history = tuple(store.load(production, record, Keyframes) for record in versions)
    if board is None or keyframes is None:
        raise RetakeRefusedError(
            f"{slug!r} has no stills yet; make them first with: br run … --stop-after keyframes"
        )
    return SavedStills(production, board, keyframes, history)


def shot_takes(history: Sequence[Keyframes]) -> dict[str, int]:
    """The highest take each shot has had in any saved version, so a new take never repeats one
    (a repeated take would be a cache hit: the same still at $0). The first take counts as 1."""
    taken: dict[str, int] = {}
    for version in history:
        for entry in version.shots:
            taken[entry.id] = max(taken.get(entry.id, 1), entry.seed or 1)
    return taken


def keyframes_context(setup: RunSetup, production: Production) -> StageContext:
    """A keyframes-stage context for `production`, so the stills are made as the stage makes
    them (its look, references and prompt)."""
    brief = ProductionBrief(
        id=production.id,
        slug=production.slug,
        title=production.title,
        target_minutes=production.target_minutes,
        folder=production_folder(setup.library_root, production),
        look=production.look,
    )
    return StageContext(
        production=brief,
        stage=KEYFRAMES,
        providers=setup.providers,
        brand=setup.brand,
        gate=setup.gates.stage(KEYFRAMES),
        registry=setup.registry,
        offline=setup.offline,
        brand_dir=setup.brand_dir,
    )


def _with_prompt(
    setup: RunSetup, board: Storyboard, shot_id: str, prompt: str, ctx: StageContext
) -> Storyboard:
    """`board` with `shot_id`'s prompt replaced, once the storyboard's prompt checks pass."""
    original = next(shot for shot in board.shots if shot.id == shot_id)
    try:  # validated, so a blank prompt is refused as the contract refuses it
        edited = Shot.model_validate({**original.model_dump(), "prompt": prompt})
    except ValidationError as error:
        details = "; ".join(validation_problems(error))
        raise RetakeRefusedError(
            f"the edited prompt for {shot_id} isn't usable: {details}"
        ) from error
    alone = Scene(id="edited", description="The edited shot.", shots=(edited,))
    problems = prompt_problems(
        _with_scenes(board, (alone,)), max_prompt_words=_max_words(setup), lead_in=ctx.look.lead_in
    )
    if problems:
        raise RetakeRefusedError("; ".join(p.message for p in problems))
    scenes = tuple(
        scene.model_copy(
            update={"shots": tuple(edited if s.id == shot_id else s for s in scene.shots)}
        )
        for scene in board.scenes
    )
    return _with_scenes(board, scenes)


def _with_scenes(board: Storyboard, scenes: tuple[Scene, ...]) -> Storyboard:
    """`board` with `scenes`, validated (shot ids and narration order still hold)."""
    return Storyboard(
        schema_version=board.schema_version,
        style=board.style,
        visual_notes=board.visual_notes,
        scenes=scenes,
    )
