"""BrandBible: the channel's voice, look, pacing, pillars and banned claims, read by every stage."""

import math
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
)

# Relative paths, resolved against the bible's own folder (see PATH_SEGMENT for the rules).
LutPath = Annotated[str, StringConstraints(pattern=rf"^({PATH_SEGMENT}/)*{PATH_SEGMENT}\.cube$")]
FontPath = Annotated[
    str, StringConstraints(pattern=rf"^({PATH_SEGMENT}/)*{PATH_SEGMENT}\.(ttf|otf)$")
]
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
    """Colour grade, palette, fonts and title styles."""

    lut: LutPath = Field(description="The grading LUT (.cube), relative to the bible's folder.")
    palette: FrozenMapping[SnakeName, HexColor] = Field(
        description="Brand colours by role, such as background, text and accent, as #RRGGBB."
    )
    fonts: FrozenMapping[SnakeName, Font] = Field(description="Fonts by role, such as title.")
    title_styles: FrozenMapping[SnakeName, TitleStyle] = Field(
        description="Title styles by name, such as chapter. The edit plan refers to them by name."
    )
    style: NonBlank | None = Field(
        default=None,
        description=(
            "The channel's colour grade in one short phrase, added to every keyframe prompt so "
            "every video shares one look. None lets each storyboard choose its film's own."
        ),
    )

    @model_validator(mode="after")
    def _styles_use_known_fonts_and_colors(self) -> Self:
        for name, style in self.title_styles.items():
            if style.font not in self.fonts:
                raise ValueError(f"title style {name!r} uses font {style.font!r}, not in fonts")
            if style.color not in self.palette:
                raise ValueError(f"title style {name!r} uses color {style.color!r}, not in palette")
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

    schema_version: Literal["1.1"] = Field(description='Version of this contract. Always "1.1".')
    narrator: Narrator = Field(description="Narrator voice and backup.")
    look: Look = Field(description="Colour grade, palette, fonts and title styles.")
    pacing: Pacing = Field(description="Narration speed, shot lengths and hook windows.")
    audio: Audio = Field(description="Loudness targets.")
    pillars: Pillars = Field(description="Content mix across pillars.")
    banned: Banned = Field(description="Banned words and claims.")
    ai_disclosure: NonBlank = Field(
        description="The AI-use disclosure added to every video description."
    )
