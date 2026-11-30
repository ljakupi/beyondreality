"""Script: the narration, as a hook and chapters of lines, each citing the claims it states."""

from typing import Annotated, ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import Artifact, ContractModel, ItemId, NonBlank, duplicates

Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class Line(ContractModel):
    """One narrated sentence or two, the unit that storyboard shots and captions refer to."""

    id: ItemId = Field(
        description="A short id, unique in the script, such as ch2-l3. Keep it on rewrites."
    )
    text: NonBlank = Field(description="The words the narrator reads, exactly as spoken.")
    claim_ids: tuple[ItemId, ...] = Field(
        description=(
            "Ids of the dossier claims this line states. Empty when the line makes no "
            "factual claim."
        )
    )
    estimated_s: Seconds = Field(
        description="How long the line takes to read, in seconds, at the brand's narration speed."
    )


class Chapter(ContractModel):
    """A titled part of the video, shown as a chapter marker and a chapter title card."""

    id: ItemId = Field(description="A short id, unique in the script, such as ch2.")
    title: NonBlank = Field(description="The chapter title shown on screen.")
    lines: tuple[Line, ...] = Field(min_length=1, description="The chapter's lines, in order.")


class Script(Artifact):
    """The full narration of a production: an opening hook, then chapters."""

    kind: ClassVar[str] = "script"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    title: NonBlank = Field(description="A working title for the video.")
    hook: tuple[Line, ...] = Field(
        min_length=1,
        description="The opening lines that make the viewer stay. They come before chapter one.",
    )
    chapters: tuple[Chapter, ...] = Field(min_length=1, description="The chapters, in order.")

    @property
    def lines(self) -> tuple[Line, ...]:
        """Every line in reading order: the hook, then each chapter's lines."""
        return self.hook + tuple(line for chapter in self.chapters for line in chapter.lines)

    @property
    def estimated_s(self) -> float:
        """The estimated length of the narration, in seconds."""
        return sum(line.estimated_s for line in self.lines)

    @property
    def claim_ids(self) -> tuple[str, ...]:
        """Every claim the script cites, once each, in the order it's first cited."""
        return tuple(dict.fromkeys(c for line in self.lines for c in line.claim_ids))

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        for label, ids in (
            ("chapter", (c.id for c in self.chapters)),
            ("line", (line.id for line in self.lines)),
        ):
            if repeated := duplicates(ids):
                raise ValueError(f"duplicate {label} id {repeated[0]!r}")
        for line in self.lines:
            if repeated := duplicates(line.claim_ids):
                raise ValueError(f"line {line.id!r} cites claim {repeated[0]!r} more than once")
        return self
