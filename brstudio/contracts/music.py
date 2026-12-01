"""Music: the beds under a production's narration, with each one's loudness and licence.

Stage 9 makes the beds and measures them, so gate 9 is a pure check: each bed's length against
the narration's, its integrated loudness against the gate's range, and the terms it was made
under. Spot effects aren't here yet; they join this artifact with long-form (M8).
"""

from itertools import pairwise
from typing import Annotated, ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import (
    TIME_TOLERANCE_S,
    Artifact,
    ContractModel,
    FileRef,
    ItemId,
    NonBlank,
    Seconds,
    SnakeName,
    Timestamp,
    duplicates,
)

# The lowest level recorded, in LUFS or dBTP: BS.1770's absolute gate. Silence measures -inf,
# which a contract can't hold, so it's floored here.
MIN_LEVEL_DB = -70.0
# A loudness or true-peak level. True peak can read a little above 0 dBTP on a clipped file.
LevelDb = Annotated[float, Field(ge=MIN_LEVEL_DB, le=20, allow_inf_nan=False)]


class Loudness(ContractModel):
    """An audio file's loudness, as FFmpeg's EBU R128 measurement read it."""

    integrated_lufs: LevelDb = Field(description="Integrated loudness, in LUFS.")
    true_peak_dbtp: LevelDb = Field(description="The highest true (oversampled) peak, in dBTP.")


class LicenceTerms(ContractModel):
    """The provider terms a file was made under: what the runner records as its licence row."""

    provider: SnakeName = Field(description="The provider that made the file, such as elevenlabs.")
    terms_url: NonBlank = Field(description="Where the terms are published.")
    terms_version: NonBlank = Field(description="The version (or date) of the terms.")
    commercial_ok: bool = Field(description="Whether the terms allow commercial use.")


class MusicBed(ContractModel):
    """One music bed: its file, where it plays, how loud it is and the terms it came with."""

    id: ItemId = Field(description="A short id, unique in the artifact, such as bed.")
    audio: FileRef = Field(description="The music audio file.")
    at_s: Timestamp = Field(description="Where the bed starts on the film's timeline, in seconds.")
    duration_s: Seconds = Field(description="The audio file's length, in seconds.")
    requested_s: Seconds = Field(description="The length asked of the music model.")
    prompt: NonBlank = Field(description="What the music model was asked for.")
    loudness: Loudness = Field(description="The file's loudness as measured.")
    licence: LicenceTerms | None = Field(
        description="The terms it was made under; null only for a fake's media, never published."
    )

    @property
    def end_s(self) -> float:
        """Where the bed ends on the film's timeline."""
        return self.at_s + self.duration_s


class Music(Artifact):
    """The music of a production: its beds in timeline order."""

    kind: ClassVar[str] = "music"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    beds: tuple[MusicBed, ...] = Field(
        min_length=1, description="The beds in timeline order, without overlaps."
    )

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        if repeated := duplicates(bed.id for bed in self.beds):
            raise ValueError(f"duplicate bed id {repeated[0]!r}")
        return self

    @model_validator(mode="after")
    def _beds_in_order(self) -> Self:
        for before, after in pairwise(self.beds):
            if after.at_s < before.end_s - TIME_TOLERANCE_S:
                raise ValueError(
                    f"bed {after.id!r} starts at {after.at_s:g} s, before {before.id!r} ends at "
                    f"{before.end_s:g} s"
                )
        return self
