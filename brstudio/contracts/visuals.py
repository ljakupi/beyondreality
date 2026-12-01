"""Visuals: each shot's keyframe and clip, with the clip's spec as FFprobe measured it.

Stage 8 makes a keyframe per shot, then animates it into a clip at least as long as the shot's
time on screen (the narration's fitted shots). The measured spec is what gate 8 checks.
"""

from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.asset import Resolution
from brstudio.contracts.base import (
    Artifact,
    ContractModel,
    FileRef,
    ItemId,
    Seconds,
    duplicates,
)


class ClipSpec(ContractModel):
    """A clip's picture format and length, read from the file."""

    resolution: Resolution = Field(description="The frame size.")
    fps: float = Field(gt=0, le=240, allow_inf_nan=False, description="Frames per second.")
    duration_s: Seconds = Field(description="The clip's length, in seconds.")


class ShotVisual(ContractModel):
    """One storyboard shot's keyframe and the clip made from it."""

    id: ItemId = Field(description="The storyboard shot id.")
    keyframe: FileRef = Field(description="The still the clip starts from.")
    keyframe_seed: int | None = Field(
        ge=0, description="The keyframe's seed, or null for the model's first take."
    )
    clip: FileRef = Field(description="The video clip.")
    requested_s: Seconds = Field(description="The clip length asked of the video model.")
    spec: ClipSpec = Field(description="The clip's format and length, as FFprobe read them.")


class Visuals(Artifact):
    """The picture of a production: a keyframe and a clip for every shot, in screen order."""

    kind: ClassVar[str] = "visuals"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    shots: tuple[ShotVisual, ...] = Field(min_length=1, description="Every shot, in order.")

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        if repeated := duplicates(shot.id for shot in self.shots):
            raise ValueError(f"duplicate shot id {repeated[0]!r}")
        return self
