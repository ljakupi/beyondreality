"""BrandBible: the channel's voice, look, pacing, pillars and banned claims, read by every stage."""

import math
import re
from enum import StrEnum
from typing import Annotated, ClassVar, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from brstudio.contracts.base import (
    PATH_SEGMENT,
    Artifact,
    ContractModel,
    FrozenMapping,
    NonBlank,
    SnakeName,
    duplicates,
)

# Relative paths, resolved against the bible's own folder (see PATH_SEGMENT for the rules).
LutPath = Annotated[str, StringConstraints(pattern=rf"^({PATH_SEGMENT}/)*{PATH_SEGMENT}\.cube$")]
FontPath = Annotated[
    str, StringConstraints(pattern=rf"^({PATH_SEGMENT}/)*{PATH_SEGMENT}\.(ttf|otf)$")
]
# A reference image under the look's folder, `looks/<name>/…`, checked against the name below.
ImagePath = Annotated[
    str, StringConstraints(pattern=rf"^({PATH_SEGMENT}/)*{PATH_SEGMENT}\.(png|jpg|jpeg)$")
]
# A look's name, as `br run --look` takes it: lowercase words joined by single hyphens.
LookName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
# A 20-character ElevenLabs voice id, or `placeholder-…` until the voice is chosen.
VoiceId = Annotated[str, StringConstraints(pattern=r"^(placeholder-[a-z0-9-]+|[A-Za-z0-9]{20})$")]
UnitInterval = Annotated[float, Field(ge=0, le=1)]


class Pillar(StrEnum):
    """The channel's content pillars. Must match brstudio.db.models.enums.Pillar (a test checks)."""

    SCIENCE = "science"
    FUTURE = "future"
    HISTORY = "history"


# The speaking rates an ElevenLabs voice takes. The narration stage keeps a corrected speed inside.
MIN_SPEED, MAX_SPEED = 0.7, 1.2


class VoiceSettings(ContractModel):
    """ElevenLabs voice settings, pinned so every chapter sounds the same."""

    stability: UnitInterval = Field(description="Higher is steadier, lower more expressive.")
    similarity_boost: UnitInterval = Field(description="How closely to match the voice.")
    style: UnitInterval = Field(description="Style exaggeration; 0 keeps the read neutral.")
    use_speaker_boost: bool = Field(description="Boost similarity to the original speaker.")
    speed: float = Field(
        ge=MIN_SPEED, le=MAX_SPEED, description="Speaking rate; 1.0 is the voice's default."
    )


class Voice(ContractModel):
    """One narrator voice."""

    voice_id: VoiceId = Field(
        description="The ElevenLabs voice id, or `placeholder-…` until the voice is chosen."
    )
    name: NonBlank = Field(description="A human-readable name for the voice.")
    settings: VoiceSettings = Field(description="Settings sent with every synthesis call.")

    @property
    def is_placeholder(self) -> bool:
        """True until a real voice is chosen (and its commercial terms checked)."""
        return self.voice_id.startswith("placeholder-")


class Narrator(ContractModel):
    """The narrator voice, and the backup used if the primary becomes unavailable."""

    primary: Voice = Field(description="The voice every video uses.")
    backup: Voice = Field(description="A different voice to fall back on.")

    @model_validator(mode="after")
    def _backup_differs(self) -> Self:
        if self.backup.voice_id == self.primary.voice_id:
            raise ValueError("the backup voice must differ from the primary voice")
        return self


class Font(ContractModel):
    """A font by family name, with the file to render it from once one is committed."""

    family: NonBlank = Field(description="Font family name, such as Inter.")
    file: FontPath | None = Field(
        default=None, description="A .ttf or .otf file, relative to the brand bible's folder."
    )


class TitleStyle(ContractModel):
    """How a title or caption card looks on screen."""

    font: SnakeName = Field(description="A key of `look.fonts`.")
    size_px: int = Field(ge=12, le=400, description="Font size in pixels at 1080p.")
    color: SnakeName = Field(description="A key of `look.palette`.")
    position: Literal["center", "lower_third", "top"] = Field(description="Where it sits.")
    fade_s: float = Field(ge=0, le=3, description="Fade in and out, in seconds.")


class Look(ContractModel):
    """The channel's colour grade (LUT), palette, fonts and title styles, shared by every look."""

    lut: LutPath = Field(description="The grading LUT (.cube), relative to the bible's folder.")
    palette: FrozenMapping[SnakeName, HexColor] = Field(
        description="Brand colours by role, such as background, text and accent, as #RRGGBB."
    )
    fonts: FrozenMapping[SnakeName, Font] = Field(description="Fonts by role, such as title.")
    title_styles: FrozenMapping[SnakeName, TitleStyle] = Field(
        description="Title styles by name, such as chapter. The edit plan refers to them by name."
    )

    @model_validator(mode="after")
    def _styles_use_known_fonts_and_colors(self) -> Self:
        for name, style in self.title_styles.items():
            if style.font not in self.fonts:
                raise ValueError(f"title style {name!r} uses font {style.font!r}, not in fonts")
            if style.color not in self.palette:
                raise ValueError(f"title style {name!r} uses color {style.color!r}, not in palette")
        return self


# How a reference image is named in a keyframe prompt: `@image_1` is the first reference.
_REFERENCE_MENTION = re.compile(r"@image_(\d+)")


class LookMotion(StrEnum):
    """How much moves in a look's clips, which picks the storyboard's motion rules."""

    RESTRAINED = "restrained"  # photoreal: little moves on its own, to avoid glitches (#123)
    ANIMATED = "animated"  # illustrated: subjects act, objects travel, secondary motion (#139)


class FilmLook(ContractModel):
    """One named look a film is made in: how keyframes are worded, guided and generated."""

    style: NonBlank = Field(
        description="The grade or style line added to every keyframe prompt, in a short phrase."
    )
    lead_in: NonBlank = Field(
        description=(
            'The opening words of every keyframe prompt, such as "Film still from a '
            'large-format science documentary:". Added in code; the storyboard writes what follows.'
        )
    )
    references: tuple[ImagePath, ...] = Field(
        description=(
            "Reference images every keyframe is guided by, in order, under `looks/<name>/` "
            "relative to the bible's folder: a style frame, then any character or object sheets. "
            "The lead-in or style names them @image_1, @image_2…"
        )
    )
    motion: LookMotion = Field(description="restrained (photoreal) or animated (illustrated).")
    image_model: SnakeName = Field(description="The models.yaml key the keyframes are made on.")
    video_model: SnakeName = Field(description="The models.yaml key the clips are made on.")
    avoid: NonBlank | None = Field(
        default=None,
        description=(
            "What no still in this look may show, added to every keyframe's and reference "
            'still\'s "Must not appear" list after the shot\'s own: for a painted look, "a '
            'photograph, photorealistic rendering" (#157). None adds nothing.'
        ),
    )

    @property
    def named_references(self) -> frozenset[int]:
        """The reference numbers the lead-in and style name (`@image_N`), from 1."""
        text = f"{self.lead_in} {self.style}"
        return frozenset(int(n) for n in _REFERENCE_MENTION.findall(text))

    @model_validator(mode="after")
    def _references_are_distinct_and_named_within_range(self) -> Self:
        if repeated := duplicates(self.references):
            raise ValueError(f"duplicate reference {repeated[0]!r}")
        beyond = sorted(n for n in self.named_references if not 1 <= n <= len(self.references))
        if beyond:
            raise ValueError(
                f"the look names @image_{beyond[0]} but has {len(self.references)} reference(s)"
            )
        return self


class ShotLength(ContractModel):
    """The range a single shot's duration must fall in."""

    min: float = Field(gt=0, le=60, description="Shortest shot, in seconds.")
    max: float = Field(gt=0, le=60, description="Longest shot, in seconds.")

    @model_validator(mode="after")
    def _min_below_max(self) -> Self:
        if self.min >= self.max:
            raise ValueError("the shortest shot must be shorter than the longest")
        return self


class Pacing(ContractModel):
    """How fast the narration and the cuts move."""

    words_per_minute: int = Field(ge=100, le=220, description="Target narration speed.")
    shot_seconds: ShotLength = Field(description="Allowed shot duration range.")
    hook_window_s: float = Field(
        ge=1, le=60, description="A long video's hook must land within this many seconds."
    )
    shorts_hook_window_s: float = Field(
        ge=0.5, le=10, description="A short's hook must land within this many seconds."
    )


class Audio(ContractModel):
    """Loudness targets for the master mix."""

    loudness_lufs: float = Field(
        ge=-30, le=-5, description="Integrated loudness target in LUFS (YouTube: -14)."
    )


# How far the mix may drift is a gate-1 threshold, so it lives in config/gates.yaml with the other
# thresholds (red line 8), not here. Docstrings become schema descriptions, so this stays a comment.
class Pillars(ContractModel):
    """The target content mix across pillars."""

    mix: FrozenMapping[Pillar, UnitInterval] = Field(
        description="Target share of videos per pillar. Every pillar appears; shares add up to 1."
    )

    @model_validator(mode="after")
    def _mix_is_complete(self) -> Self:
        if set(self.mix) != set(Pillar):
            raise ValueError(f"the mix must list every pillar once: {', '.join(Pillar)}")
        total = sum(self.mix.values())
        if not math.isclose(total, 1.0, abs_tol=1e-9):
            raise ValueError(f"the pillar shares must add up to 1 (they add up to {total:.2f})")
        return self


class Banned(ContractModel):
    """Words that titles must avoid and claims the script must never make."""

    words: tuple[NonBlank, ...] = Field(description="Words banned from titles and descriptions.")
    claims: tuple[NonBlank, ...] = Field(description="Claims the narration must never make.")

    @model_validator(mode="after")
    def _no_duplicates(self) -> Self:
        for label, items in (("word", self.words), ("claim", self.claims)):
            seen: set[str] = set()
            for item in items:
                key = item.strip().casefold()
                if key in seen:
                    raise ValueError(f"duplicate banned {label} {item!r}")
                seen.add(key)
        return self


class BrandBible(Artifact):
    """The channel's identity. Generators follow it and critics grade against it."""

    kind: ClassVar[str] = "brand_bible"

    # 2.0 replaced `look.style` with named `looks` and a `default_look` (#139, ADR 0032); 2.1
    # added a look's optional `avoid` (#157).
    schema_version: Literal["2.1"] = Field(description='Version of this contract. Always "2.1".')
    narrator: Narrator = Field(description="Narrator voice and backup.")
    look: Look = Field(description="Colour grade, palette, fonts and title styles.")
    looks: FrozenMapping[LookName, FilmLook] = Field(
        min_length=1,
        description="The looks a film can be made in, by name (`br run --look <name>`).",
    )
    default_look: LookName = Field(description="The look a new production gets without --look.")
    pacing: Pacing = Field(description="Narration speed, shot lengths and hook windows.")
    audio: Audio = Field(description="Loudness targets.")
    pillars: Pillars = Field(description="Content mix across pillars.")
    banned: Banned = Field(description="Banned words and claims.")
    ai_disclosure: NonBlank = Field(
        description="The AI-use disclosure added to every video description."
    )

    @model_validator(mode="after")
    def _default_look_is_known(self) -> Self:
        if self.default_look not in self.looks:
            known = ", ".join(sorted(self.looks))
            raise ValueError(f"default_look {self.default_look!r} isn't one of the looks: {known}")
        return self

    @model_validator(mode="after")
    def _references_sit_in_their_looks_folder(self) -> Self:
        for name, look in self.looks.items():
            for path in look.references:
                if not path.startswith(f"looks/{name}/"):
                    raise ValueError(f"look {name!r}: reference {path!r} isn't under looks/{name}/")
        return self
