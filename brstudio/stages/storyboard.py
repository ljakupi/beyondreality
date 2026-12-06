"""Stage 6, storyboard v0: the text model turns the script into scenes of shots.

The gate is deterministic (`find_problems`): every script line is shown, in order, by shots
that fit the video model's clip limits, and the shots add up to the narration's length within
a tolerance from `gates.yaml`. A retry regenerates only the scenes with problems, and splices
them back in; a problem of the whole storyboard (its length, or lines out of order)
regenerates all of it.

The production's look (#139) picks the prompt's motion rules (restrained or animated), fixes the
film's style, and sets the clip limits through its video model. Its lead-in opens every
keyframe prompt in code, so the storyboard writes what follows it and the word limit doesn't
count it.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import ValidationError

from brstudio.contracts.base import validation_problems
from brstudio.contracts.brand import FilmLook
from brstudio.contracts.gate import GateResult
from brstudio.contracts.script import Script
from brstudio.contracts.storyboard import Scene, Storyboard
from brstudio.errors import StageInputError, StageOutputError
from brstudio.providers.base import Message, TextRequest
from brstudio.stages.base import StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.prompts import load_prompt

NAME = "storyboard"
PROMPT = "storyboard/storyboard.v13"
SCENES_PROMPT = "storyboard/scenes.v12"
# The registry key from models.yaml (red line 8). Visuals v0 (#26) makes every shot an
# image-to-video clip on the look's video model, so every shot must fit its limits; the cost
# router (#45) will route each tier to its own model.
MODEL_KEY = "openai_text"
# Room for a long storyboard as JSON plus the model's reasoning; the reservation counts it all.
MAX_OUTPUT_TOKENS = 16_000
DURATION_TOLERANCE = "duration_tolerance"
MAX_PROMPT_WORDS = "max_prompt_words"


@dataclass(frozen=True, slots=True)
class ClipLimits:
    """The shortest and longest clip the video model makes, in seconds; None is unchecked."""

    min_s: float | None
    max_s: float | None


@dataclass(frozen=True, slots=True)
class Problem:
    """One thing the gate found, and the scene to regenerate for it (None: the whole board)."""

    scene_id: str | None
    message: str


@dataclass(frozen=True, slots=True)
class StoryboardInputs:
    """The script to illustrate, and the lengths its shots must keep to."""

    script: Script
    limits: ClipLimits
    shot_min_s: float
    shot_max_s: float
    tolerance: float
    max_prompt_words: int | None = None  # the keyframe prompt's word limit; None checks none
    look: FilmLook | None = None  # the production's look; None is only for the pure checks


def clip_limits(ctx: StageContext) -> ClipLimits:
    """The look's video model's clip limits, from models.yaml."""
    limits = ctx.registry.get(ctx.look.video_model).limits
    return ClipLimits(limits.min_clip_s, limits.max_clip_s)


def _gate_settings(ctx: StageContext) -> tuple[ClipLimits, float]:
    """The clip limits and length tolerance, the same for the inputs and the gate."""
    return clip_limits(ctx), ctx.gate.threshold(DURATION_TOLERANCE)


def shot_range(brand_min: float, brand_max: float, limits: ClipLimits) -> tuple[float, float]:
    """The brand's preferred shot lengths, kept inside what the video model can make.

    If the two don't overlap, the model's limits win: a shot it can't make is no use.
    """
    low = brand_min if limits.min_s is None else max(brand_min, limits.min_s)
    high = brand_max if limits.max_s is None else min(brand_max, limits.max_s)
    if low <= high:
        return low, high
    # No overlap: fill in an unset side from the set one, so the range is never inverted.
    floor = limits.min_s if limits.min_s is not None else min(brand_min, high)
    ceiling = limits.max_s if limits.max_s is not None else max(brand_max, low)
    return floor, ceiling


def inputs(ctx: StageContext, upstream: Upstream) -> StoryboardInputs:
    """The script, the clip limits, the brand's shot lengths and the length tolerance."""
    limits, tolerance = _gate_settings(ctx)
    pacing = ctx.brand.pacing.shot_seconds
    shot_min_s, shot_max_s = shot_range(pacing.min, pacing.max, limits)
    return StoryboardInputs(
        script=upstream.require(Script),
        limits=limits,
        shot_min_s=shot_min_s,
        shot_max_s=shot_max_s,
        tolerance=tolerance,
        max_prompt_words=int(ctx.gate.threshold(MAX_PROMPT_WORDS)),
        look=ctx.look,
    )


# --- the checks ------------------------------------------------------------------------


def find_problems(  # noqa: PLR0913  (the board, its script, two limits and two prompt rules)
    board: Storyboard,
    script: Script,
    limits: ClipLimits,
    tolerance: float,
    *,
    max_prompt_words: int | None = None,
    lead_in: str | None = None,
) -> tuple[Problem, ...]:
    """Everything wrong with `board` as a picture of `script`, each with the scene to fix."""
    return (
        *_missing_notes(board),
        *_unknown_subjects(board),
        *_uncovered_lines(board, script),
        *_unknown_lines(board, script),
        *_out_of_order(board, script),
        *_clip_lengths(board, limits),
        *_total_length(board, script, tolerance),
        *_long_prompts(board, max_prompt_words),
        *_repeated_lead_ins(board, lead_in),
    )


def prompt_problems(
    board: Storyboard, *, max_prompt_words: int | None, lead_in: str | None
) -> tuple[Problem, ...]:
    """The keyframe-prompt checks alone (the word limit and a repeated lead-in), for a prompt
    edited outside the stage, as `br retake --prompt-file` does."""
    return (*_long_prompts(board, max_prompt_words), *_repeated_lead_ins(board, lead_in))


def _missing_notes(board: Storyboard) -> list[Problem]:
    """A storyboard without the film's visual notes, which its shots are meant to follow."""
    if board.visual_notes:
        return []
    return [
        Problem(
            None,
            "The storyboard has no visual notes. Write them first: for each recurring or "
            "impossible subject, how it really looks, moves and is lit, and how image models "
            "get it wrong. Then write every shot to follow them.",
        )
    ]


def _unknown_subjects(board: Storyboard) -> list[Problem]:
    """Shot subjects that match no visual note's subject (#158). With no notes at all, the
    missing notes are the problem, so their subjects aren't checked against nothing."""
    known = [note.subject for note in board.visual_notes]
    if not known:
        return []
    listed = ", ".join(repr(subject) for subject in known)
    scenes = _scene_of_shots(board)
    return [
        Problem(
            scenes[shot.id],
            f"Shot {shot.id} lists the subject {subject!r}, which no visual note has: list only "
            f"the visual notes' subjects, each written exactly as its note writes it ({listed}), "
            "or leave it out.",
        )
        for shot in board.shots
        for subject in shot.subjects
        if subject not in known
    ]


def _long_prompts(board: Storyboard, max_words: int | None) -> list[Problem]:
    """Shots whose keyframe prompt runs past the word limit (the look's lead-in, the style and
    the exclusions are added later, so they don't count)."""
    if max_words is None:
        return []
    scenes = _scene_of_shots(board)
    return [
        Problem(
            scenes[shot.id],
            f"Shot {shot.id}'s prompt runs {words} words; keep it to {max_words} or fewer: the "
            "hero subject, the layers and the light. The look's lead-in, the film's style and "
            "the exclusions are added for you and don't count.",
        )
        for shot in board.shots
        if (words := len(shot.prompt.split())) > max_words
    ]


def _repeated_lead_ins(board: Storyboard, lead_in: str | None) -> list[Problem]:
    """Shots whose prompt opens with the look's lead-in, which code adds in front of it."""
    if lead_in is None:
        return []
    opening = _words(lead_in)
    scenes = _scene_of_shots(board)
    return [
        Problem(
            scenes[shot.id],
            f'Shot {shot.id}\'s prompt repeats the lead-in "{lead_in.strip()}", which is added '
            "in front of every prompt for you: start with the hero subject.",
        )
        for shot in board.shots
        if _words(shot.prompt)[: len(opening)] == opening
    ]


def _words(text: str) -> list[str]:
    """`text`'s words, lowercased and without the punctuation around them."""
    return [word.strip(".,:;!?\"'").casefold() for word in text.split()]


def _scene_of_shots(board: Storyboard) -> dict[str, str]:
    """Each shot's scene id."""
    return {shot.id: scene.id for scene in board.scenes for shot in scene.shots}


def _first_scene_of_lines(board: Storyboard) -> dict[str, str]:
    """For each line a shot shows, the scene of the first shot showing it."""
    found: dict[str, str] = {}
    for scene in board.scenes:
        for shot in scene.shots:
            for line_id in shot.line_ids:
                found.setdefault(line_id, scene.id)
    return found


def _uncovered_lines(board: Storyboard, script: Script) -> list[Problem]:
    shown = _first_scene_of_lines(board)
    lines = script.lines
    problems = []
    for index, line in enumerate(lines):
        if line.id in shown:
            continue
        before = next((other for other in reversed(lines[:index]) if other.id in shown), None)
        after = next((other for other in lines[index + 1 :] if other.id in shown), None)
        if before is not None:
            where, scene = f"after the shots for {before.id}", shown[before.id]
        elif after is not None:
            where, scene = f"before the shots for {after.id}", shown[after.id]
        else:
            where, scene = "where it belongs", None  # no shot shows any script line
        problems.append(
            Problem(scene, f'Line {line.id} ("{line.text}") has no shot: add one {where}.')
        )
    return problems


def _unknown_lines(board: Storyboard, script: Script) -> list[Problem]:
    known = {line.id for line in script.lines}
    scenes = _scene_of_shots(board)
    return [
        Problem(
            scenes[shot.id],
            f"Shot {shot.id} shows line {line_id}, which isn't in the script: use only the "
            "script's line ids.",
        )
        for shot in board.shots
        for line_id in shot.line_ids
        if line_id not in known
    ]


def _out_of_order(board: Storyboard, script: Script) -> list[Problem]:
    """A shot that shows a line while an earlier script line is still to come later."""
    order = {line.id: index for index, line in enumerate(script.lines)}
    sequence = [  # each known line once, with the shot that first shows it, in screen order
        (line_id, shot.id) for shot in board.shots for line_id in shot.line_ids if line_id in order
    ]
    first = list(dict.fromkeys(line_id for line_id, _ in sequence))
    shot_of = dict(reversed(sequence))
    problems = []
    for position, line_id in enumerate(first):
        later = [other for other in first[position + 1 :] if order[other] < order[line_id]]
        if later:
            earliest = min(later, key=order.__getitem__)
            shot = shot_of[line_id]
            message = (
                f"Shot {shot} shows line {line_id} before {earliest}: follow the script's order."
            )
            # Fixing the order can move lines between scenes, so the whole board is redone.
            problems.append(Problem(None, message))
    return problems


def _clip_lengths(board: Storyboard, limits: ClipLimits) -> list[Problem]:
    scenes = _scene_of_shots(board)
    problems = []
    for shot in board.shots:
        length = f"Shot {shot.id} runs {shot.duration_s:g} s"
        if limits.max_s is not None and shot.duration_s > limits.max_s:
            fix = f"split it into shots of {limits.max_s:g} s or less"
            message = (
                f"{length}, longer than the {limits.max_s:g} s the video model can make: {fix}."
            )
            problems.append(Problem(scenes[shot.id], message))
        elif limits.min_s is not None and shot.duration_s < limits.min_s:
            fix = "lengthen it or merge it with the next shot"
            message = (
                f"{length}, shorter than the {limits.min_s:g} s the video model can make: {fix}."
            )
            problems.append(Problem(scenes[shot.id], message))
    return problems


def _total_length(board: Storyboard, script: Script, tolerance: float) -> list[Problem]:
    target, total = script.estimated_s, board.duration_s
    if abs(total - target) <= tolerance * target:
        return []
    low, high = target * (1 - tolerance), target * (1 + tolerance)
    return [
        Problem(
            None,
            f"The shots add up to {total:.1f} s, but the narration runs about {target:.1f} s: "
            f"keep the total within {tolerance:.0%} ({low:.2f}-{high:.2f} s).",
        )
    ]


def _scores(board: Storyboard, script: Script, limits: ClipLimits) -> dict[str, float]:
    shown = set(_first_scene_of_lines(board))
    covered = sum(line.id in shown for line in script.lines)
    fitting = sum(
        (limits.min_s is None or shot.duration_s >= limits.min_s)
        and (limits.max_s is None or shot.duration_s <= limits.max_s)
        for shot in board.shots
    )
    return {
        "line_coverage": covered / len(script.lines),
        "shots_within_clip_limits": fitting / len(board.shots),
        "duration_ratio": round(board.duration_s / script.estimated_s, 4),
    }


# --- the stage -----------------------------------------------------------------------


async def gate(ctx: StageContext, artifact: Storyboard) -> GateResult:
    """Gate v0: schema, line coverage and order, clip limits and total length. No critic."""
    schema = schema_gate(artifact)
    if not schema.passed:
        return schema
    script = ctx.upstream.require(Script)
    limits, tolerance = _gate_settings(ctx)
    words = int(ctx.gate.threshold(MAX_PROMPT_WORDS))
    problems = find_problems(
        artifact, script, limits, tolerance, max_prompt_words=words, lead_in=ctx.look.lead_in
    )
    return GateResult(
        schema_version="1.0",
        passed=not problems,
        scores={**schema.scores, **_scores(artifact, script, limits)},
        feedback=tuple(p.message for p in problems),
        escalate=False,
    )


async def run(ctx: StageContext, inputs: StoryboardInputs) -> Storyboard:
    """Write the storyboard; on a retry, rewrite only the scenes the gate found problems in."""
    previous = ctx.previous_as(Storyboard) if ctx.attempt > 1 else None
    failing = _failing_scenes(previous, inputs) if previous is not None else None
    if previous is None or not failing:
        board = await _ask(ctx, render_prompt(ctx, inputs))
    else:
        replacement = await _ask(ctx, render_scenes_prompt(ctx, inputs, previous, failing))
        try:
            board = splice(previous, replacement, failing)
        except StageOutputError as error:
            # The new scenes don't fit around the kept ones: redo the whole storyboard instead.
            ctx.log.warning("storyboard.splice_failed", error=str(error))
            failing = ()
            board = await _ask(ctx, render_prompt(ctx, inputs))
    board = with_look(board, _look(inputs).style)
    ctx.log.info(
        "storyboard.written",
        scenes=len(board.scenes),
        shots=len(board.shots),
        duration_s=round(board.duration_s, 1),
        regenerated=list(failing) if failing else "all",
    )
    return board


def with_look(board: Storyboard, style: str) -> Storyboard:
    """`board` with the look's style as its film's style, whatever the model wrote (#136)."""
    if board.style == style:
        return board
    return board.model_copy(update={"style": style})


def _look(inputs: StoryboardInputs) -> FilmLook:
    """The production's look, which the stage always gives (only pure checks go without)."""
    if inputs.look is None:
        raise StageInputError("the storyboard needs the production's look")
    return inputs.look


def _failing_scenes(previous: Storyboard, inputs: StoryboardInputs) -> tuple[str, ...]:
    """The scenes to regenerate, in order; empty when a problem concerns the whole storyboard."""
    problems = find_problems(
        previous,
        inputs.script,
        inputs.limits,
        inputs.tolerance,
        max_prompt_words=inputs.max_prompt_words,
        lead_in=inputs.look.lead_in if inputs.look is not None else None,
    )
    if not problems or any(p.scene_id is None for p in problems):
        return ()
    named = {p.scene_id for p in problems}
    return tuple(scene.id for scene in previous.scenes if scene.id in named)


async def _ask(ctx: StageContext, prompt: str) -> Storyboard:
    request = TextRequest(
        model_key=MODEL_KEY,
        messages=(Message("user", prompt),),
        production_id=ctx.production.id,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    result = await ctx.providers.text.generate_structured(request, Storyboard)
    return result.value


def splice(previous: Storyboard, replacement: Storyboard, scene_ids: Sequence[str]) -> Storyboard:
    """`previous` with each of `scene_ids` swapped for the replacement scene of the same id.
    The film's visual notes stay `previous`'s.

    A scene the model didn't send back stays as it was, so the gate judges it again. A new shot
    whose id another scene already has gets the next free `sh<N>` id (shot ids only matter
    inside the storyboard). A splice that breaks the narration order raises StageOutputError.
    """
    kept = (scene for scene in previous.scenes if scene.id not in scene_ids)
    taken = {shot.id for scene in kept for shot in scene.shots}
    numbers = (_shot_number(shot.id) for shot in (*previous.shots, *replacement.shots))
    next_number = max(numbers, default=0) + 1
    new: dict[str, Scene] = {}
    for scene in replacement.scenes:
        if scene.id in scene_ids:
            new[scene.id], next_number = _renumbered(scene, taken, next_number)
    scenes = tuple(new.get(scene.id, scene) for scene in previous.scenes)
    try:
        return Storyboard(
            schema_version=previous.schema_version,
            style=previous.style,
            visual_notes=previous.visual_notes,
            scenes=scenes,
        )
    except ValidationError as error:
        problems = "; ".join(validation_problems(error))
        raise StageOutputError(
            f"the regenerated scenes don't fit the storyboard: {problems}"
        ) from error


def _renumbered(scene: Scene, taken: set[str], next_number: int) -> tuple[Scene, int]:
    """`scene` with each shot id in `taken` replaced by `sh<next_number>`, counting up.

    Adds the scene's final ids to `taken`, and returns the next free number.
    """
    shots = []
    for shot in scene.shots:
        fresh = shot
        if shot.id in taken:
            fresh = shot.model_copy(update={"id": f"sh{next_number}"})
            next_number += 1
        taken.add(fresh.id)
        shots.append(fresh)
    return scene.model_copy(update={"shots": tuple(shots)}), next_number


def _shot_number(shot_id: str) -> int:
    """The N of an `sh<N>` shot id, or 0 for any other id."""
    match = re.fullmatch(r"sh(\d+)", shot_id)
    return int(match.group(1)) if match else 0


def render_prompt(ctx: StageContext, inputs: StoryboardInputs) -> str:
    """The prompt for a whole storyboard, with the last gate's feedback on a retry."""
    return load_prompt(PROMPT).render(
        **_shared(inputs),
        look_style=_look(inputs).style,
        feedback=ctx.feedback if ctx.attempt > 1 else (),
    )


def render_scenes_prompt(
    ctx: StageContext, inputs: StoryboardInputs, previous: Storyboard, scene_ids: Sequence[str]
) -> str:
    """The prompt to rewrite only `scene_ids` of `previous`, with the gate's feedback."""
    return load_prompt(SCENES_PROMPT).render(
        **_shared(inputs),
        storyboard=previous.model_dump_json(indent=2),
        scene_ids=tuple(scene_ids),
        feedback=ctx.feedback,
    )


def _shared(inputs: StoryboardInputs) -> dict[str, object]:
    """The values both prompts take: the script's lines, the lengths to keep to, and the look's
    lead-in and motion rules."""
    script = inputs.script
    look = _look(inputs)
    return {
        "lead_in": look.lead_in.strip(),
        "motion": look.motion.value,
        "chapters": (
            (None, "Hook", script.hook),
            *((c.id, c.title, c.lines) for c in script.chapters),
        ),
        "total_s": f"{script.estimated_s:.1f}",
        "shot_min_s": f"{inputs.shot_min_s:g}",
        "shot_max_s": f"{inputs.shot_max_s:g}",
        "clip_max_s": f"{inputs.limits.max_s:g}" if inputs.limits.max_s else None,
        "clip_min_s": f"{inputs.limits.min_s:g}" if inputs.limits.min_s else None,
        "tolerance": f"{inputs.tolerance:.0%}",
        "max_prompt_words": inputs.max_prompt_words,
    }


STAGE = StageSpec(name=NAME, output=Storyboard, inputs=inputs, run=run, gate=gate)
