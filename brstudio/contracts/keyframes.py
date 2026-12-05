"""Keyframes: each shot's still, made in the production's look, before any clip is paid for.

The keyframes stage makes one still per storyboard shot; the visuals stage animates each into a
clip. Kept as its own artifact so `br run --stop-after keyframes` can stop on the stills and a
rerun makes the clips from them without paying for them again (#139, ADR 0032).
"""

from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import (
    Artifact,
    ContractModel,
    FileRef,
    ItemId,
    NonBlank,
    duplicates,
)
from brstudio.contracts.brand import LookName


class ShotKeyframe(ContractModel):
    """One storyboard shot's still."""

    id: ItemId = Field(description="The storyboard shot id.")
    keyframe: FileRef = Field(description="The still, which the shot's clip starts from.")
    seed: int | None = Field(ge=0, description="The still's seed, or null for the first take.")


class SubjectReference(ContractModel):
    """One recurring subject's reference still, which every shot showing it is sent."""

    subject: NonBlank = Field(description="The visual note's subject, as the note writes it.")
    still: FileRef = Field(description="The subject shown whole and alone, in the look.")
    seed: int | None = Field(ge=0, description="The still's seed, or null for the first take.")


class Keyframes(Artifact):
    """A production's stills: one per storyboard shot, in screen order, all in one look."""

    kind: ClassVar[str] = "keyframes"

    # 1.1 added the subject `references` (#158).
    schema_version: Literal["1.1"] = Field(description='Version of this contract. Always "1.1".')
    look: LookName = Field(description="The brand-bible look the stills were made in.")
    references: tuple[SubjectReference, ...] = Field(
        description=(
            "A reference still for each visual-note subject that two or more shots show, in the "
            "notes' order, sent with every shot that shows it; empty when the look's image "
            "model takes no reference images."
        )
    )
    shots: tuple[ShotKeyframe, ...] = Field(min_length=1, description="Every shot, in order.")

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        if repeated := duplicates(shot.id for shot in self.shots):
            raise ValueError(f"duplicate shot id {repeated[0]!r}")
        if repeated := duplicates(ref.subject for ref in self.references):
            raise ValueError(f"duplicate reference subject {repeated[0]!r}")
        return self
