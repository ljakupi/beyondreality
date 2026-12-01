"""Render: an export of the edit plan that an editor rendered, with its format as FFprobe read it.

Stage 11 (assembly) makes one for the master. Gate 11 compares `spec` with the edit plan, and
QC (stage 12) and review read `file`. Codec and container are the editor's choice, not the
plan's, so they're recorded here.
"""

from typing import ClassVar, Literal, Self

from pydantic import Field, model_validator

from brstudio.contracts.asset import Resolution
from brstudio.contracts.base import Artifact, ContractModel, FileRef, NonBlank, Seconds, SnakeName

RENDERS_FOLDER = "renders"


class RenderSpec(ContractModel):
    """A rendered file's picture and sound, read from the file."""

    resolution: Resolution = Field(description="The frame size.")
    fps: float = Field(gt=0, le=240, allow_inf_nan=False, description="Frames per second.")
    duration_s: Seconds = Field(description="The file's length (its longest track), in seconds.")
    video_duration_s: Seconds = Field(description="The picture track's length, in seconds.")
    audio_duration_s: Seconds = Field(description="The sound track's length, in seconds.")
    video_codec: NonBlank = Field(description="The picture's codec, such as h264.")
    audio_codec: NonBlank = Field(description="The sound's codec, such as aac.")
    sample_rate_hz: int = Field(ge=8000, le=192000, description="The sound's sample rate.")


class Render(Artifact):
    """One rendered export of a production's edit plan."""

    kind: ClassVar[str] = "render"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    export: SnakeName = Field(description="The edit plan export this renders, such as master.")
    editor: SnakeName = Field(description="The editor adapter that rendered it, such as ffmpeg.")
    encoder: NonBlank = Field(description="The video encoder used, such as h264_videotoolbox.")
    file: FileRef = Field(description="The rendered file, in the production's renders folder.")
    spec: RenderSpec = Field(description="The file's format and length, as FFprobe read them.")

    @model_validator(mode="after")
    def _in_the_renders_folder(self) -> Self:
        folder, _, name = self.file.path.partition("/")
        if folder != RENDERS_FOLDER or not name or "/" in name:
            raise ValueError(
                f"the render must be directly in {RENDERS_FOLDER}/, not at {self.file.path!r}"
            )
        return self
