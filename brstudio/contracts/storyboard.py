"""Storyboard: the script as scenes of shots, each with its generation prompt, camera and tier.

2.1 adds the film's `visual_notes` (#152, ADR 0034): how each of its recurring or impossible
subjects really looks and moves, worked out from the topic before any shot is written. 2.2 adds
each shot's `subjects` (#158): the notes' subjects it shows, so a subject that recurs is drawn
from one reference still. 2.3 adds each note's `reference` (#172, ADR 0037): only a subject whose
identity drifts without one, a person's or animal's face, markings or clothing, gets that still.
A saved 2.0 or 2.1 file reads as 2.3 without notes or subjects where it had none, and a 2.2 file
with a reference for every note, as it had (`contracts/upgrades.py`).
"""

from enum import StrEnum
from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import (
    Artifact,
    ContractModel,
    ItemId,
    NonBlank,
    Seconds,
    duplicates,
)


class CameraMove(StrEnum):
    """How the camera moves during a shot."""

    STATIC = "static"
    PUSH_IN = "push_in"
    PULL_OUT = "pull_out"
    PAN_LEFT = "pan_left"
    PAN_RIGHT = "pan_right"
    TILT_UP = "tilt_up"
    TILT_DOWN = "tilt_down"
    ORBIT = "orbit"
    TRACKING = "tracking"


class ShotTier(StrEnum):
    """How a shot is made, which sets its cost.

    hero: a premium video model, for the few shots that carry the film.
    motion: the budget video model.
    still: a generated image with a programmatic camera move.
    """

    HERO = "hero"
    MOTION = "motion"
    STILL = "still"


class Shot(ContractModel):
    """One continuous clip on screen, illustrating one or more narration lines."""

    id: ItemId = Field(description="A short id, unique in the storyboard, such as sh12.")
    line_ids: tuple[ItemId, ...] = Field(
        min_length=1,
        description=(
            "Ids of the script lines heard during this shot, in order. A long line may span "
            "several consecutive shots."
        ),
    )
    duration_s: Seconds = Field(description="How long the shot is on screen, in seconds.")
    prompt: NonBlank = Field(
        description="What the image or clip shows: subject, setting, composition, lighting, style."
    )
    negative_prompt: NonBlank | None = Field(
        description=(
            'What must not appear in the shot, comma-separated, such as "aurora, light beams, '
            "text\", or null for none. It's added to both the keyframe and the clip prompt."
        )
    )
    camera_move: CameraMove = Field(description="How the camera moves.")
    atmosphere: NonBlank = Field(description="Mood, light and weather, in a few words.")
    motion: NonBlank = Field(
        description=(
            "What moves in the clip and how, for the video model: the subject's motion, the "
            "environment's (wind, water, clouds, people) at its pace, and what stays perfectly "
            "still. The camera move is separate."
        )
    )
    tier: ShotTier = Field(description="How the shot is made. Use hero sparingly.")
    subjects: tuple[NonBlank, ...] = Field(
        description=(
            "The visual notes' subjects this shot shows, each exactly as the note's subject is "
            "written; empty if none."
        )
    )


class VisualNote(ContractModel):
    """How one of the film's subjects really looks and moves, for every shot that shows it."""

    subject: NonBlank = Field(
        description="The subject, as the shots name it, such as 'the glacier' or 'the crowd'."
    )
    appearance: NonBlank = Field(
        description=(
            "How it really looks: its shape, size against familiar things, material and colour, "
            "how light falls on it, and how it appears from the film's vantage points."
        )
    )
    motion: NonBlank = Field(
        description="How it moves, at what pace, or that it stays perfectly still and rigid."
    )
    pitfalls: NonBlank = Field(
        description=(
            "The wrong shapes and looks an image model tends to give it, comma-separated, for "
            "the negative prompt of every shot that shows it."
        )
    )
    reference: bool = Field(
        description=(
            "True for a person or animal whose face, markings, hair or clothing must stay the "
            "same in every shot that shows it: it gets one reference still that those shots "
            "copy. False for an object, plant, place, material or phenomenon, which its "
            "appearance words hold; a reference still would fix its pose and framing in every "
            "shot."
        )
    )


class Scene(ContractModel):
    """A run of shots in one place or on one idea."""

    id: ItemId = Field(description="A short id, unique in the storyboard, such as sc3.")
    description: NonBlank = Field(description="What the scene shows, in one sentence.")
    shots: tuple[Shot, ...] = Field(min_length=1, description="The scene's shots, in order.")


class Storyboard(Artifact):
    """The visual plan of a production: every narration line, shot by shot."""

    kind: ClassVar[str] = "storyboard"

    # 2.0 added each shot's required `motion` and the film's required `style` (#123, ADR 0029);
    # 2.1 the film's `visual_notes` (#152, ADR 0034); 2.2 each shot's `subjects` (#158); 2.3
    # each note's `reference` (#172, ADR 0037).
    schema_version: Literal["2.3"] = Field(description='Version of this contract. Always "2.3".')
    style: NonBlank = Field(
        description=(
            "One short phrase for the whole film's photographic look, such as a film stock or "
            "grade and its grain. It's added to every keyframe prompt, so shots keep one look."
        )
    )
    visual_notes: tuple[VisualNote, ...] = Field(
        description=(
            "Written before any shot: one note for each recurring or impossible subject of this "
            "film, worked out from real physics, geometry and scale, and at least one (the "
            "film's main subject). Every shot that shows a subject follows its note."
        )
    )
    scenes: tuple[Scene, ...] = Field(min_length=1, description="The scenes, in order.")

    @property
    def shots(self) -> tuple[Shot, ...]:
        """Every shot in screen order."""
        return tuple(shot for scene in self.scenes for shot in scene.shots)

    @property
    def duration_s(self) -> float:
        """The storyboard's total length, in seconds."""
        return sum(shot.duration_s for shot in self.shots)

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        for label, ids in (
            ("scene", (s.id for s in self.scenes)),
            ("shot", (s.id for s in self.shots)),
        ):
            if repeated := duplicates(ids):
                raise ValueError(f"duplicate {label} id {repeated[0]!r}")
        return self

    @model_validator(mode="after")
    def _lines_follow_the_narration(self) -> Self:
        # Narration is heard once, in order: reading every shot's lines in screen order, a line
        # may repeat only while it's still being heard, never after another line has started.
        heard: set[str] = set()
        current: str | None = None
        for shot in self.shots:
            if repeated := duplicates(shot.line_ids):
                raise ValueError(f"shot {shot.id!r} lists line {repeated[0]!r} more than once")
            for line_id in shot.line_ids:
                if line_id == current:
                    continue
                if line_id in heard:
                    raise ValueError(
                        f"shot {shot.id!r} returns to line {line_id!r} after the narration moved on"
                    )
                heard.add(line_id)
                current = line_id
        return self
