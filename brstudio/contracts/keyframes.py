"""Keyframes: each shot's still, made in the production's look, before any clip is paid for.

The keyframes stage makes one still per storyboard shot; the visuals stage animates each into a
clip. Kept as its own artifact so `br run --stop-after keyframes` can stop on the stills and a
rerun makes the clips from them without paying for them again (#139, ADR 0032).
"""

from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import Artifact, ContractModel, FileRef, ItemId, duplicates
from brstudio.contracts.brand import LookName


class ShotKeyframe(ContractModel):
    """One storyboard shot's still."""

    id: ItemId = Field(description="The storyboard shot id.")
    keyframe: FileRef = Field(description="The still, which the shot's clip starts from.")
    seed: int | None = Field(ge=0, description="The still's seed, or null for the first take.")


class Keyframes(Artifact):
    """A production's stills: one per storyboard shot, in screen order, all in one look."""

    kind: ClassVar[str] = "keyframes"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    look: LookName = Field(description="The brand-bible look the stills were made in.")
    shots: tuple[ShotKeyframe, ...] = Field(min_length=1, description="Every shot, in order.")

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        if repeated := duplicates(shot.id for shot in self.shots):
            raise ValueError(f"duplicate shot id {repeated[0]!r}")
        return self
