"""AssetRef: the record of one media file — what it is, where it lives, its hash and who made it."""

from enum import StrEnum
from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.base import (
    Artifact,
    ContractModel,
    NonBlank,
    RelativePath,
    Seconds,
    Sha256,
    SnakeName,
)


class MediaKind(StrEnum):
    """What a media file holds."""

    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"


class Resolution(ContractModel):
    """A frame size in pixels."""

    width: int = Field(ge=1, le=16384, description="Width in pixels.")
    height: int = Field(ge=1, le=16384, description="Height in pixels.")


# The optional fields each kind of media must have; the others must be null.
_REQUIRED: dict[MediaKind, tuple[str, frozenset[str]]] = {
    MediaKind.IMAGE: ("an image", frozenset({"resolution"})),
    MediaKind.VIDEO: ("a video", frozenset({"duration_s", "resolution", "fps"})),
    MediaKind.AUDIO: ("an audio file", frozenset({"duration_s"})),
}
_ARTICLE = {"duration_s": "a", "resolution": "a", "fps": "an"}


class AssetRef(Artifact):
    """One generated or derived media file in a production's library."""

    kind: ClassVar[str] = "asset_ref"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    media: MediaKind = Field(description="Whether the file is an image, a video or audio.")
    path: RelativePath = Field(
        description="Where the file is, relative to the production's library folder."
    )
    sha256: Sha256 = Field(description="The file's SHA-256, as 64 lowercase hex characters.")
    duration_s: Seconds | None = Field(
        description="Length in seconds for video and audio; null for an image."
    )
    resolution: Resolution | None = Field(
        description="Frame size for an image or a video; null for audio."
    )
    fps: float | None = Field(
        gt=0, le=240, allow_inf_nan=False, description="Frames per second for a video; else null."
    )
    provider: SnakeName | None = Field(
        description="The provider that generated the file, or null when our own code made it."
    )
    model: NonBlank | None = Field(
        description="The provider's model that generated the file, or null when provider is null."
    )

    @model_validator(mode="after")
    def _fields_fit_the_media(self) -> Self:
        noun, required = _REQUIRED[self.media]
        for field, article in _ARTICLE.items():
            present = getattr(self, field) is not None
            if field in required and not present:
                raise ValueError(f"{noun} needs {article} {field}")
            if field not in required and present:
                raise ValueError(f"{noun} has no {field}; set it to null")
        return self

    @model_validator(mode="after")
    def _provider_and_model_together(self) -> Self:
        if (self.provider is None) != (self.model is None):
            raise ValueError("provider and model are both set or both null")
        return self
