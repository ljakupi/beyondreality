"""Narration: the voice tracks of a production, their word timings, and shots fitted to them.

Stage 7 speaks the hook and each chapter as its own track, aligns every word to its script
line, and retimes the storyboard's shots to the real audio. The storyboard stays the plan; the
`shots` here are when each shot is really on screen.

1.1 adds `alignment_file` to each track and to the narration: the same word timings as an
`Alignment` file of their own, for the edit plan and captions (ADR 0023).
"""

from collections.abc import Sequence
from itertools import pairwise
from typing import Annotated, ClassVar, Literal, Protocol, Self

from pydantic import Field, model_validator

from brstudio.contracts.alignment import Alignment, Word
from brstudio.contracts.base import (
    TIME_TOLERANCE_S,
    Artifact,
    ContractModel,
    FileRef,
    ItemId,
    NonBlank,
    Seconds,
    Timestamp,
    duplicates,
)
from brstudio.contracts.brand import MAX_SPEED, MIN_SPEED

# The quietest peak recorded: digital silence has no finite level in dBFS.
MIN_PEAK_DBFS = -120.0
# A peak level in dBFS: full scale is 0, silence is floored at MIN_PEAK_DBFS.
PeakDbfs = Annotated[float, Field(ge=MIN_PEAK_DBFS, le=0, allow_inf_nan=False)]


class NarrationTrack(ContractModel):
    """One spoken part of the narration (the hook, or one chapter) as one audio file."""

    id: ItemId = Field(description='The part spoken: "hook", or the script\'s chapter id.')
    audio: FileRef = Field(description="The narration audio file.")
    at_s: Timestamp = Field(description="Where the track starts on the narration's timeline.")
    peak_dbfs: PeakDbfs = Field(description="The audio's highest sample level, in dBFS.")
    speed: float = Field(
        ge=MIN_SPEED,
        le=MAX_SPEED,
        description="The speaking rate it was made at; 1.0 is the voice's default.",
    )
    seed: int | None = Field(
        ge=0, le=4_294_967_295, description="The take's seed, or null for the voice's first take."
    )
    alignment_loss: float | None = Field(
        ge=0,
        allow_inf_nan=False,
        description="The aligner's loss for the whole track (lower is better); null if unknown.",
    )
    alignment: Alignment = Field(
        description="Every word with its line id, in seconds from the start of this track."
    )
    alignment_file: FileRef | None = Field(
        description="This track's alignment as an Alignment JSON file; null if none was written."
    )

    @property
    def duration_s(self) -> float:
        """The track's length: its audio's."""
        return self.alignment.duration_s

    @property
    def end_s(self) -> float:
        """Where the track ends on the narration's timeline."""
        return self.at_s + self.duration_s


class ShotTiming(ContractModel):
    """When a storyboard shot is on screen, fitted to the narration."""

    id: ItemId = Field(description="The storyboard shot id.")
    at_s: Timestamp = Field(description="Where the shot starts, in seconds.")
    duration_s: Seconds = Field(description="How long the shot is on screen, in seconds.")

    @property
    def end_s(self) -> float:
        """Where the shot ends."""
        return self.at_s + self.duration_s


class Narration(Artifact):
    """A production's narration: its tracks end to end, and its shots fitted to them."""

    kind: ClassVar[str] = "narration"

    schema_version: Literal["1.1"] = Field(description='Version of this contract. Always "1.1".')
    voice_id: NonBlank = Field(description="The brand-bible voice every track is spoken in.")
    tracks: tuple[NarrationTrack, ...] = Field(
        min_length=1, description="The tracks in order, back to back from 0 s."
    )
    shots: tuple[ShotTiming, ...] = Field(
        min_length=1,
        description="Every storyboard shot in order, back to back from 0 s to the narration's end.",
    )
    alignment_file: FileRef | None = Field(
        description=(
            "The whole narration's alignment (combined_alignment) as an Alignment JSON file, for "
            "captions; null if none was written."
        )
    )

    @property
    def duration_s(self) -> float:
        """The whole narration's length: where the last track ends."""
        return self.tracks[-1].end_s

    def combined_alignment(self) -> Alignment:
        """Every word of every track on the narration's one timeline, for captions."""
        words = tuple(
            Word(
                text=word.text,
                start_s=round(track.at_s + word.start_s, 6),
                end_s=round(track.at_s + word.end_s, 6),
                line_id=word.line_id,
            )
            for track in self.tracks
            for word in track.alignment.words
        )
        return Alignment(schema_version="1.0", duration_s=self.duration_s, words=words)

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        for label, ids in (
            ("track", (t.id for t in self.tracks)),
            ("shot", (s.id for s in self.shots)),
        ):
            if repeated := duplicates(ids):
                raise ValueError(f"duplicate {label} id {repeated[0]!r}")
        owner: dict[str, str] = {}
        for track in self.tracks:
            for line_id in dict.fromkeys(w.line_id for w in track.alignment.words):
                if line_id in owner:
                    raise ValueError(
                        f"line {line_id!r} is spoken in tracks {owner[line_id]!r} and {track.id!r}"
                    )
                owner[line_id] = track.id
        return self

    @model_validator(mode="after")
    def _tracks_back_to_back(self) -> Self:
        _contiguous("track", self.tracks)
        return self

    @model_validator(mode="after")
    def _shots_cover_the_narration(self) -> Self:
        _contiguous("shot", self.shots)
        end, last = self.duration_s, self.shots[-1]
        if abs(last.end_s - end) > TIME_TOLERANCE_S:
            raise ValueError(
                f"the last shot {last.id!r} ends at {last.end_s:g} s, but the narration ends at "
                f"{end:g} s"
            )
        return self


class _OnTimeline(Protocol):
    """A track or a shot, for the shared back-to-back check."""

    @property
    def id(self) -> str: ...

    @property
    def at_s(self) -> float: ...

    @property
    def end_s(self) -> float: ...


def _contiguous(label: str, items: Sequence[_OnTimeline]) -> None:
    """Raise unless `items` start at 0 s and each starts where the one before ends."""
    first = items[0]
    if first.at_s > TIME_TOLERANCE_S:
        raise ValueError(f"the first {label} {first.id!r} starts at {first.at_s:g} s, not 0 s")
    for before, after in pairwise(items):
        drift = after.at_s - before.end_s
        if abs(drift) > TIME_TOLERANCE_S:
            what = "a gap" if drift > 0 else "an overlap"
            raise ValueError(
                f"{what} of {abs(drift):g} s between {label} {before.id!r} (ends "
                f"{before.end_s:g} s) and {label} {after.id!r} (starts {after.at_s:g} s)"
            )
