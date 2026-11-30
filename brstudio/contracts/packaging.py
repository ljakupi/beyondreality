"""Packaging: the title options, description, tags, chapters and thumbnail concepts of a video."""

from itertools import pairwise
from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import Artifact, ContractModel, NonBlank, SnakeName


class ChapterMarker(ContractModel):
    """A chapter timestamp, listed in the description so YouTube shows chapters."""

    at_s: float = Field(
        ge=0, allow_inf_nan=False, description="Where the chapter starts, in seconds."
    )
    title: NonBlank = Field(description="The chapter's name as viewers see it.")


class ThumbnailConcept(ContractModel):
    """One thumbnail idea, for the thumbnail stage to render."""

    idea: NonBlank = Field(
        description=(
            "What the image shows, concretely enough to generate it: subject, framing, mood."
        )
    )
    overlay_text: NonBlank | None = Field(
        description="A few large words on the image, or null for none."
    )
    palette: tuple[SnakeName, ...] = Field(
        min_length=1,
        description="The brand colour roles it uses, such as accent: keys of the brand palette.",
    )


class Packaging(Artifact):
    """How a video is presented on the platform: choices of title and thumbnail, plus metadata."""

    kind: ClassVar[str] = "packaging"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    titles: tuple[NonBlank, ...] = Field(
        min_length=10,
        max_length=10,
        description="Exactly 10 different title options, best first.",
    )
    description: NonBlank = Field(
        description="The video description, including the sources the narration relies on."
    )
    tags: tuple[NonBlank, ...] = Field(min_length=1, description="Search tags, each different.")
    chapters: tuple[ChapterMarker, ...] = Field(
        min_length=1, description="Chapter markers in time order. The first starts at 0."
    )
    thumbnail_concepts: tuple[ThumbnailConcept, ...] = Field(
        min_length=3,
        max_length=3,
        description="Exactly 3 different thumbnail ideas.",
    )

    @model_validator(mode="after")
    def _no_repeats(self) -> Self:
        for label, items in (
            ("title", self.titles),
            ("tag", self.tags),
            ("thumbnail idea", tuple(c.idea for c in self.thumbnail_concepts)),
        ):
            seen: set[str] = set()
            for item in items:
                key = " ".join(item.split()).casefold()
                if key in seen:
                    raise ValueError(f"duplicate {label} {item!r} (case and spacing ignored)")
                seen.add(key)
        return self

    @model_validator(mode="after")
    def _chapters_in_order(self) -> Self:
        if self.chapters[0].at_s != 0:
            raise ValueError("the first chapter must start at 0 s")
        for before, after in pairwise(self.chapters):
            if after.at_s <= before.at_s:
                raise ValueError(
                    f"chapter {after.title!r} at {after.at_s} s must start after {before.at_s} s"
                )
        return self
