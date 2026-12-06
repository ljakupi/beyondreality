"""How a shot's still is asked for in the production's look, shared by the keyframes stage, by
visuals when a retry needs a new still, and by `br retake`.

A still is asked of the look's image model with the look's reference images, its prompt opening
with the look's lead-in (#139, ADR 0032). Equal requests are sent once (`fanout`).

A subject two or more shots show gets a reference still of its own first, made from its visual
note, when the look's image model takes reference images. Every shot that lists the subject is
sent that still after the look's own and told to keep the subject identical to it (#158).
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from brstudio.contracts.brand import FilmLook
from brstudio.contracts.keyframes import SubjectReference
from brstudio.contracts.storyboard import Shot, Storyboard, VisualNote
from brstudio.errors import StageInputError
from brstudio.media.image import image_suffix
from brstudio.providers.base import GeneratedMedia, ImageRequest
from brstudio.stages.base import NamedMedia, StageContext
from brstudio.stages.fanout import ProviderSemaphores, fan_out
from brstudio.stages.shot_prompts import keyframe_prompt, reference_prompt

# The master's frame, the smallest keyframe asked for. The still may come back larger (2k on the
# shipped model); the clip model takes its shape, and gate 8 checks the clip, not the still.
KEYFRAME_SIZE = (1920, 1080)
_NOT_ALNUM = re.compile(r"[^a-z0-9]+")
RECURRING = 2  # shots that list a subject before it gets a reference still of its own


@dataclass(frozen=True, slots=True)
class StillSpec:
    """How a production's stills are asked for: its look, the film's style, the references
    every still is sent, the most its image model takes, and each recurring subject's still."""

    look_name: str
    look: FilmLook
    style: str  # the storyboard's style, which is the look's (storyboard.with_look)
    references: tuple[Path, ...]  # the look's reference images, resolved against the brand folder
    max_images: int | None  # the image model's most reference images; None: it takes none
    subjects: tuple[tuple[str, Path], ...] = ()  # (subject, its reference still), notes order

    @property
    def room(self) -> int:
        """How many subject references a still can carry beside `references`."""
        if self.max_images is None:
            return 0
        return max(self.max_images - len(self.references), 0)


def still_spec(
    ctx: StageContext, board: Storyboard, saved: Sequence[SubjectReference] = ()
) -> StillSpec:
    """The production's look, its reference images and the `saved` subject references (from
    the keyframes artifact), each checked to exist before any call."""
    look = ctx.look
    references = tuple(ctx.brand_dir / relative for relative in look.references)
    missing = [str(path) for path in references if not path.is_file()]
    if missing:
        raise StageInputError(
            f"the {ctx.look_name} look's reference images are missing: {', '.join(missing)}. "
            "Run: uv run br brand check"
        )
    subjects = tuple((ref.subject, ctx.production.folder / ref.still.path) for ref in saved)
    lost = [str(path) for _, path in subjects if not path.is_file()]
    if lost:
        raise StageInputError(f"the saved subject reference stills are missing: {', '.join(lost)}")
    max_images = ctx.registry.get(look.image_model).limits.max_images
    return StillSpec(ctx.look_name, look, board.style, references, max_images, subjects)


def recurring_subjects(board: Storyboard) -> tuple[VisualNote, ...]:
    """The visual notes that ask for a reference still and whose subject two or more shots
    list, in the notes' order. A note without `reference` is held by its words: a reference
    still would fix its pose and framing in every shot (#172, ADR 0037)."""
    counts: dict[str, int] = {}
    for shot in board.shots:
        for subject in set(shot.subjects):
            counts[subject] = counts.get(subject, 0) + 1
    seen: set[str] = set()
    recurring: list[VisualNote] = []
    for note in board.visual_notes:
        if note.reference and counts.get(note.subject, 0) >= RECURRING and note.subject not in seen:
            seen.add(note.subject)
            recurring.append(note)
    return tuple(recurring)


def subjects_to_reference(spec: StillSpec, board: Storyboard) -> tuple[VisualNote, ...]:
    """The recurring subjects to make a reference still of: those some shot's still has room to
    carry (the first `room` it lists, in the notes' order), so none is made that no still is sent.
    None when the look's image model takes no reference images, or the look's own fill it."""
    if spec.room == 0:
        return ()
    recurring = recurring_subjects(board)
    carried: set[str] = set()
    for shot in board.shots:
        listed = [note.subject for note in recurring if note.subject in shot.subjects]
        carried.update(listed[: spec.room])
    return tuple(note for note in recurring if note.subject in carried)


def reference_request(
    ctx: StageContext, note: VisualNote, spec: StillSpec, seed: int | None
) -> ImageRequest:
    """A recurring subject's reference still: the look's image model and references, the
    subject alone as its note describes it."""
    width, height = KEYFRAME_SIZE
    return ImageRequest(
        model_key=spec.look.image_model,
        prompt=reference_prompt(
            note, lead_in=spec.look.lead_in, style=spec.style, avoid=spec.look.avoid
        ),
        width=width,
        height=height,
        seed=seed,
        production_id=ctx.production.id,
        references=spec.references,
    )


def listed_subjects(shot: Shot, spec: StillSpec) -> tuple[tuple[str, Path], ...]:
    """The reference stills of the subjects `shot` lists, in the notes' order."""
    return tuple((subject, path) for subject, path in spec.subjects if subject in shot.subjects)


def shots_sent(board: Storyboard, spec: StillSpec, subject: str) -> tuple[str, ...]:
    """The shots whose still is sent `subject`'s reference: those that list it, within the
    image model's room after the look's own (as `carried_subjects` sends them), in screen order."""
    return tuple(
        shot.id
        for shot in board.shots
        if any(name == subject for name, _ in listed_subjects(shot, spec)[: spec.room])
    )


def carried_subjects(
    ctx: StageContext, shot: Shot, spec: StillSpec
) -> tuple[tuple[str, Path], ...]:
    """The subject references `shot`'s still is sent: those it lists, as many as the image
    model has room for after the look's own, in the notes' order. The rest are logged."""
    listed = listed_subjects(shot, spec)
    carried = listed[: spec.room]
    if len(carried) < len(listed):
        ctx.log.warning(
            "stills.subject_references_left_out",
            shot=shot.id,
            left_out=[subject for subject, _ in listed[len(carried) :]],
            max_images=spec.max_images,
        )
    return carried


def still_request(ctx: StageContext, shot: Shot, spec: StillSpec, seed: int | None) -> ImageRequest:
    """One shot's still: the look's image model and references, then the reference stills of
    the subjects it shows, and the full keyframe prompt naming each of those images."""
    carried = carried_subjects(ctx, shot, spec)
    first = len(spec.references) + 1
    keep = tuple((subject, number) for number, (subject, _) in enumerate(carried, start=first))
    width, height = KEYFRAME_SIZE
    return ImageRequest(
        model_key=spec.look.image_model,
        prompt=keyframe_prompt(
            shot, lead_in=spec.look.lead_in, style=spec.style, keep=keep, avoid=spec.look.avoid
        ),
        width=width,
        height=height,
        seed=seed,
        production_id=ctx.production.id,
        references=spec.references + tuple(path for _, path in carried),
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


def reference_name(subject: str, still: GeneratedMedia) -> str:
    """Where a subject's reference still goes in the production folder."""
    return f"images/ref-{subject_slug(subject)}-{still.sha256[:8]}{image_suffix(still.path)}"


def named_reference(subject: str, request: ImageRequest, still: GeneratedMedia) -> NamedMedia:
    """A subject's reference still under its library name, with its model and prompt."""
    name = reference_name(subject, still)
    return NamedMedia(name, still, request.model_key, prompt=request.prompt)


def subject_slug(subject: str) -> str:
    """`subject` as ASCII letters and digits, lowercased, other runs as `-` ("subject" if none
    are left), short enough for a file name."""
    ascii_text = unicodedata.normalize("NFKD", subject).encode("ascii", "ignore").decode("ascii")
    slug = _NOT_ALNUM.sub("-", ascii_text.lower()).strip("-")[:40].rstrip("-")
    return slug or "subject"
