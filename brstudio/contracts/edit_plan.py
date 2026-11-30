"""EditPlan: the timeline every editor renders, compiled from storyboard, alignment and assets.

No LLM ever writes an edit plan (CLAUDE.md red line 7). The compiler (#28) builds it, and each
editor adapter reads it without reaching into stage internals.
"""

from collections.abc import Sequence
from enum import StrEnum
from itertools import pairwise
from typing import ClassVar, Literal, Protocol, Self

from pydantic import Field, model_validator

from brstudio.contracts.asset import Resolution
from brstudio.contracts.base import (
    TIME_TOLERANCE_S,
    Artifact,
    ContractModel,
    ItemId,
    NonBlank,
    RelativePath,
    Seconds,
    Sha256,
    Slug,
    SnakeName,
    Timestamp,
    duplicates,
)
from brstudio.contracts.brand import LutPath
from brstudio.contracts.packaging import ChapterMarker
from brstudio.contracts.storyboard import CameraMove


class FileRef(ContractModel):
    """A file in the production's library, with the hash it must still have."""

    path: RelativePath = Field(description="The file, relative to the production's library folder.")
    sha256: Sha256 = Field(description="The file's SHA-256 when the plan was compiled.")


class Production(ContractModel):
    """Which production this is and the master's frame format."""

    slug: Slug = Field(description="The production's slug, such as earth-rings.")
    title: NonBlank = Field(description="The video's title.")
    fps: float = Field(gt=0, le=240, allow_inf_nan=False, description="Master frame rate.")
    resolution: Resolution = Field(description="Master frame size, such as 1920 by 1080.")


class LutFile(ContractModel):
    """The grading LUT, with the hash it must still have."""

    path: LutPath = Field(
        description="The .cube file, relative to the repository root, such as brand/look.cube."
    )
    sha256: Sha256 = Field(description="The file's SHA-256 when the plan was compiled.")


class BrandLook(ContractModel):
    """The brand settings the render applies to the whole film."""

    lut: LutFile = Field(description="The grading LUT applied to the whole picture.")
    loudness_lufs: float = Field(ge=-30, le=-5, description="Integrated loudness target in LUFS.")


class TransitionType(StrEnum):
    """How one clip gives way to the next."""

    CROSSFADE = "crossfade"
    DIP_TO_BLACK = "dip_to_black"


class Transition(ContractModel):
    """A transition centred on the cut after a clip; clips don't move to make room for it.

    A crossfade shows half its length of each clip's source beyond the cut (the handles). A dip to
    black fades each clip within its own frames. See ADR 0009.
    """

    type: TransitionType = Field(description="The kind of transition.")
    duration_s: Seconds = Field(description="How long the transition lasts, in seconds.")


class VideoClip(ContractModel):
    """One shot's clip on the picture track."""

    id: ItemId = Field(description="The storyboard shot id.")
    asset: FileRef = Field(description="The video file the clip comes from.")
    in_s: Timestamp = Field(description="Where the clip starts within the file, in seconds.")
    out_s: Timestamp = Field(description="Where the clip ends within the file, in seconds.")
    at_s: Timestamp = Field(description="Where the clip starts on the timeline, in seconds.")
    motion: CameraMove = Field(description="A programmatic camera move; static for none.")
    transition_out: Transition | None = Field(
        description="The transition into the next clip, or null for a straight cut."
    )

    @property
    def duration_s(self) -> float:
        """How long the clip is on screen."""
        return self.out_s - self.in_s

    @property
    def end_s(self) -> float:
        """Where the clip ends on the timeline."""
        return self.at_s + self.duration_s

    @model_validator(mode="after")
    def _ends_after_it_starts(self) -> Self:
        if self.out_s <= self.in_s:
            raise ValueError(
                f"clip {self.id!r} must end after it starts: in_s {self.in_s:g} s, "
                f"out_s {self.out_s:g} s"
            )
        return self


class NarrationClip(ContractModel):
    """A narration audio file on the timeline, with its word timings."""

    asset: FileRef = Field(description="The narration audio file.")
    at_s: Timestamp = Field(description="Where it starts on the timeline, in seconds.")
    duration_s: Seconds = Field(description="How long it plays, in seconds.")
    alignment: FileRef = Field(description="The alignment file with this audio's word timings.")


class MusicClip(ContractModel):
    """A music bed on the timeline."""

    asset: FileRef = Field(description="The music audio file.")
    at_s: Timestamp = Field(description="Where it starts on the timeline, in seconds.")
    duration_s: Seconds = Field(description="How long it plays, in seconds.")
    duck_db: float | None = Field(
        ge=-40, le=0, description="How far the music drops under narration, in dB; null for none."
    )


class SfxClip(ContractModel):
    """A sound effect on the timeline. Effects may overlap each other."""

    asset: FileRef = Field(description="The sound-effect audio file.")
    at_s: Timestamp = Field(description="Where it starts on the timeline, in seconds.")
    duration_s: Seconds = Field(description="How long it plays, in seconds.")


class TitleCard(ContractModel):
    """Text on screen, such as a chapter title."""

    text: NonBlank = Field(description="The text shown.")
    at_s: Timestamp = Field(description="When it appears, in seconds.")
    duration_s: Seconds = Field(description="How long it stays, in seconds.")
    style: SnakeName = Field(description="A title style from the brand bible, such as chapter.")


class Tracks(ContractModel):
    """The timeline: picture, three audio tracks and titles."""

    v1: tuple[VideoClip, ...] = Field(
        min_length=1, description="Picture clips from 0 s, back to back with no gaps or overlaps."
    )
    a1_narration: tuple[NarrationClip, ...] = Field(
        description="Narration, in order, without overlaps."
    )
    a2_music: tuple[MusicClip, ...] = Field(description="Music beds, in order, without overlaps.")
    a3_sfx: tuple[SfxClip, ...] = Field(description="Sound effects; they may overlap.")
    t1_titles: tuple[TitleCard, ...] = Field(description="Titles, in order, without overlaps.")


class Captions(ContractModel):
    """Where captions come from and how they're delivered."""

    source: FileRef = Field(description="The alignment file of the full narration.")
    burn_in: bool = Field(description="True to draw captions into the picture.")
    sidecar: Literal["srt", "vtt"] | None = Field(
        description="The caption file format written next to the render, or null for none."
    )

    @model_validator(mode="after")
    def _delivered_somehow(self) -> Self:
        if not self.burn_in and self.sidecar is None:
            raise ValueError("captions must be burned in or written as a sidecar")
        return self


class Aspect(StrEnum):
    """An export's frame shape."""

    WIDE = "16:9"
    VERTICAL = "9:16"
    SQUARE = "1:1"


class Reframe(StrEnum):
    """How a 16:9 picture is cropped to another aspect."""

    SUBJECT_TRACK = "subject_track"
    CENTER = "center"


class Export(ContractModel):
    """One file to render from the timeline: the full master or a range of it."""

    name: SnakeName = Field(description="A unique name, such as master or short_01.")
    aspect: Aspect = Field(description="The frame shape.")
    from_s: Timestamp | None = Field(
        description="Where the range starts, in seconds; null with to_s for the full film."
    )
    to_s: Timestamp | None = Field(
        description="Where the range ends, in seconds; null with from_s for the full film."
    )
    reframe: Reframe | None = Field(
        description="How to crop to a 9:16 or 1:1 aspect; null for 16:9."
    )

    @property
    def is_full(self) -> bool:
        """True when the export covers the whole film."""
        return self.from_s is None

    @model_validator(mode="after")
    def _range_and_reframe(self) -> Self:
        if (self.from_s is None) != (self.to_s is None):
            raise ValueError(f"export {self.name!r} needs both from_s and to_s, or neither")
        if self.from_s is not None and self.to_s is not None and self.to_s <= self.from_s:
            raise ValueError(
                f"export {self.name!r} must end after it starts: from_s {self.from_s:g} s, "
                f"to_s {self.to_s:g} s"
            )
        if self.aspect is Aspect.WIDE and self.reframe is not None:
            raise ValueError(f"export {self.name!r} is 16:9, so it has no reframe")
        if self.aspect is not Aspect.WIDE and self.reframe is None:
            raise ValueError(f"export {self.name!r} is {self.aspect}, so it needs a reframe")
        return self


class _Timed(Protocol):
    """Anything placed on the timeline, for the shared track checks."""

    @property
    def at_s(self) -> float: ...

    @property
    def duration_s(self) -> float: ...


def _check_track(
    label: str, noun: str, items: Sequence[_Timed], film_end: float, *, overlap: bool
) -> None:
    """Raise if an item ends after the film or, unless `overlap`, starts before the last ends.

    `label` names an item ("music clip") and `noun` refers back to the previous one ("clip").
    """
    for n, item in enumerate(items, start=1):
        end = item.at_s + item.duration_s
        if end > film_end + TIME_TOLERANCE_S:
            raise ValueError(
                f"{label} {n} ends at {end:g} s, after the film ends at {film_end:g} s"
            )
    if overlap:
        return
    for n, (before, after) in enumerate(pairwise(items), start=2):
        before_end = before.at_s + before.duration_s
        if after.at_s < before_end - TIME_TOLERANCE_S:
            raise ValueError(
                f"{label} {n} starts at {after.at_s:g} s, before {noun} {n - 1} "
                f"ends at {before_end:g} s"
            )


class EditPlan(Artifact):
    """The whole timeline of a production and the files to render from it."""

    kind: ClassVar[str] = "edit_plan"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    production: Production = Field(description="The production and its master format.")
    brand: BrandLook = Field(description="The LUT and loudness target.")
    tracks: Tracks = Field(description="Picture, narration, music, effects and titles.")
    captions: Captions = Field(description="Caption source and delivery.")
    chapters: tuple[ChapterMarker, ...] = Field(
        min_length=1, description="Chapter markers in time order, the first at 0 s."
    )
    exports: tuple[Export, ...] = Field(
        min_length=1, description="Files to render, including at least one full 16:9 master."
    )

    @property
    def duration_s(self) -> float:
        """The film's length: where the last picture clip ends."""
        return self.tracks.v1[-1].end_s

    @model_validator(mode="after")
    def _picture_is_contiguous(self) -> Self:
        clips = self.tracks.v1
        if repeated := duplicates(clip.id for clip in clips):
            raise ValueError(f"duplicate v1 clip id {repeated[0]!r}")
        if clips[0].at_s > TIME_TOLERANCE_S:
            raise ValueError(f"v1 must start at 0 s; {clips[0].id!r} starts at {clips[0].at_s:g} s")
        for before, after in pairwise(clips):
            drift = after.at_s - before.end_s
            where = (
                f"{before.id!r} (ends {before.end_s:g} s) and {after.id!r} "
                f"(starts {after.at_s:g} s)"
            )
            if drift > TIME_TOLERANCE_S:
                raise ValueError(f"v1 has a gap of {drift:g} s between {where}")
            if drift < -TIME_TOLERANCE_S:
                raise ValueError(f"v1 clips {where} overlap by {-drift:g} s")
        return self

    @model_validator(mode="after")
    def _transitions_fit(self) -> Self:
        clips = self.tracks.v1
        for n, clip in enumerate(clips):
            transition = clip.transition_out
            if transition is None:
                continue
            neighbours = clips[n : n + 2]
            if len(neighbours) == 1 and transition.type is TransitionType.CROSSFADE:
                raise ValueError(f"the last clip {clip.id!r} can't crossfade; use dip_to_black")
            if any(transition.duration_s >= c.duration_s for c in neighbours):
                sizes = " and ".join(f"{c.id!r} ({c.duration_s:g} s)" for c in neighbours)
                raise ValueError(f"transition after {clip.id!r} must be shorter than {sizes}")
            if transition.type is TransitionType.CROSSFADE:
                # Centred on the cut, a crossfade shows half its length of the next clip's
                # source before in_s (ADR 0009). The frames after the outgoing clip's out_s
                # depend on the file's length, which gate 10 checks.
                incoming, lead_in = neighbours[1], transition.duration_s / 2
                if incoming.in_s < lead_in - TIME_TOLERANCE_S:
                    raise ValueError(
                        f"crossfade into {incoming.id!r} needs {lead_in:g} s of its source "
                        f"before in_s, which is {incoming.in_s:g} s"
                    )
        return self

    @model_validator(mode="after")
    def _everything_within_the_film(self) -> Self:
        end = self.duration_s
        tracks = self.tracks
        _check_track("narration clip", "clip", tracks.a1_narration, end, overlap=False)
        _check_track("music clip", "clip", tracks.a2_music, end, overlap=False)
        _check_track("sfx clip", "clip", tracks.a3_sfx, end, overlap=True)
        _check_track("title", "title", tracks.t1_titles, end, overlap=False)
        return self

    @model_validator(mode="after")
    def _chapters_in_order(self) -> Self:
        if self.chapters[0].at_s != 0:
            raise ValueError("the first chapter must start at 0 s")
        for before, after in pairwise(self.chapters):
            if after.at_s <= before.at_s:
                raise ValueError(
                    f"chapter {after.title!r} at {after.at_s:g} s must start after "
                    f"{before.at_s:g} s"
                )
        last = self.chapters[-1]
        if last.at_s >= self.duration_s:
            raise ValueError(
                f"chapter {last.title!r} starts at {last.at_s:g} s, at or after the end of the "
                f"film ({self.duration_s:g} s)"
            )
        return self

    @model_validator(mode="after")
    def _exports_fit(self) -> Self:
        if repeated := duplicates(export.name for export in self.exports):
            raise ValueError(f"duplicate export name {repeated[0]!r}")
        if not any(e.is_full and e.aspect is Aspect.WIDE for e in self.exports):
            raise ValueError("at least one export must be the full film at 16:9 (the master)")
        for export in self.exports:
            if export.to_s is not None and export.to_s > self.duration_s + TIME_TOLERANCE_S:
                raise ValueError(
                    f"export {export.name!r} ends at {export.to_s:g} s, after the film ends at "
                    f"{self.duration_s:g} s"
                )
        return self
