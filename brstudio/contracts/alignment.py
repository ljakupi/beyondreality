"""Alignment: when each narrated word is spoken, and which script line it belongs to."""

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
)


class Word(ContractModel):
    """One spoken word and its timing in the audio."""

    text: NonBlank = Field(description="The word as written in the script, with punctuation.")
    start_s: Timestamp = Field(description="When the word starts, in seconds from the audio start.")
    end_s: Timestamp = Field(description="When the word ends, in seconds from the audio start.")
    line_id: ItemId = Field(description="The id of the script line the word belongs to.")


class Alignment(Artifact):
    """Word timings for one narration audio file, from forced alignment."""

    kind: ClassVar[str] = "alignment"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    duration_s: Seconds = Field(description="The length of the aligned audio, in seconds.")
    words: tuple[Word, ...] = Field(
        min_length=1, description="Every spoken word, in order, without overlaps."
    )

    @property
    def line_spans(self) -> dict[str, tuple[float, float]]:
        """Each line's (start, end) in seconds, from its first word's start to its last's end."""
        spans: dict[str, tuple[float, float]] = {}
        for word in self.words:
            start = spans.get(word.line_id, (word.start_s, word.end_s))[0]
            spans[word.line_id] = (start, word.end_s)
        return spans

    @model_validator(mode="after")
    def _words_in_order(self) -> Self:
        named = [f"word {i} ({w.text!r})" for i, w in enumerate(self.words)]
        for name, word in zip(named, self.words, strict=True):
            if word.end_s < word.start_s:
                raise ValueError(f"{name} ends before it starts")
        for i, (before, after) in enumerate(pairwise(self.words), start=1):
            if after.start_s < before.end_s:
                raise ValueError(
                    f"{named[i]} starts at {after.start_s} s, before word {i - 1} ends "
                    f"at {before.end_s} s"
                )
        if self.words[-1].end_s > self.duration_s + TIME_TOLERANCE_S:
            raise ValueError(f"{named[-1]} ends after the audio ({self.duration_s} s)")
        return self

    @model_validator(mode="after")
    def _lines_are_contiguous(self) -> Self:
        ended: set[str] = set()
        for i, (before, after) in enumerate(pairwise(self.words), start=1):
            if after.line_id != before.line_id:
                ended.add(before.line_id)
                if after.line_id in ended:
                    raise ValueError(
                        f"word {i} ({after.text!r}) returns to line {after.line_id!r} "
                        "after it ended"
                    )
        return self
