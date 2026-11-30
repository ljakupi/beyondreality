"""SoundPlan: the music beds and spot sound effects a production needs, for the music stage."""

from itertools import pairwise
from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import (
    TIME_TOLERANCE_S,
    Artifact,
    ContractModel,
    ItemId,
    NonBlank,
    Seconds,
    Timestamp,
    duplicates,
)


class MusicCue(ContractModel):
    """A music bed under part of the film."""

    id: ItemId = Field(description="A short id, unique in the plan, such as m1.")
    at_s: Timestamp = Field(description="Where the bed starts on the film's timeline, in seconds.")
    duration_s: Seconds = Field(description="How long the bed plays, in seconds.")
    prompt: NonBlank = Field(
        description="The music to generate: genre, mood, instruments and tempo. No lyrics."
    )


class SfxCue(ContractModel):
    """A short sound effect tied to a shot."""

    id: ItemId = Field(description="A short id, unique in the plan, such as x4.")
    shot_id: ItemId = Field(description="The id of the storyboard shot the effect plays in.")
    offset_s: Timestamp = Field(description="Where the effect starts, in seconds into the shot.")
    duration_s: Seconds = Field(description="How long the effect lasts, in seconds.")
    prompt: NonBlank = Field(description="The sound to generate, in a few concrete words.")


class SoundPlan(Artifact):
    """Every music and sound-effect cue of a production."""

    kind: ClassVar[str] = "sound_plan"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    music: tuple[MusicCue, ...] = Field(
        min_length=1, description="Music beds in timeline order, without overlaps."
    )
    sfx: tuple[SfxCue, ...] = Field(description="Sound effects; empty when the film needs none.")

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        ids = [cue.id for cue in self.music] + [cue.id for cue in self.sfx]
        if repeated := duplicates(ids):
            raise ValueError(f"duplicate cue id {repeated[0]!r}")
        return self

    @model_validator(mode="after")
    def _music_in_order(self) -> Self:
        for before, after in pairwise(self.music):
            end = before.at_s + before.duration_s
            if after.at_s < end - TIME_TOLERANCE_S:
                raise ValueError(
                    f"music cue {after.id!r} starts at {after.at_s} s, before {before.id!r} "
                    f"ends at {end} s"
                )
        return self
