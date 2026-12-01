"""The editor seam: what every editor adapter offers, so stages never depend on one editor.

An adapter reads only the `EditPlan` and the files it names, never stage internals or the
database (.claude/rules/media.md). `build` turns the plan into the editor's own form (a
filtergraph, a project) in a working folder; `render` turns that into a file for one export.
Measuring the file is the caller's job: editors sit beside `media` and don't import it.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from brstudio.contracts.edit_plan import EditPlan, Export


class Capability(StrEnum):
    """Something an edit plan can ask for, which an editor may or may not do yet."""

    CUT = "cut"
    CROSSFADE = "crossfade"
    DIP_TO_BLACK = "dip_to_black"
    NARRATION = "narration"
    MUSIC = "music"
    SFX = "sfx"
    MOTION = "motion"
    TITLES = "titles"
    LUT = "lut"
    LOUDNESS = "loudness"
    CAPTION_BURN_IN = "caption_burn_in"
    CAPTION_SIDECAR = "caption_sidecar"
    RANGE_EXPORT = "range_export"
    REFRAME = "reframe"


@dataclass(frozen=True, slots=True)
class BuildResult:
    """A plan built for one editor: the plan, its working folder and the editor's own form.

    `script` is the built form on disk (a filtergraph, a project file). `skipped` names what
    the plan asks for that this editor leaves out for now, so the caller can log it.
    """

    editor: str
    plan: EditPlan
    workdir: Path
    script: Path
    skipped: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RenderedExport:
    """A rendered export: the file in the build's working folder and the encoder that made it."""

    export: str
    path: Path
    encoder: str


class EditorAdapter(Protocol):
    """An editor: it builds an edit plan, then renders each of the plan's exports."""

    @property
    def name(self) -> str:
        """The editor's name, such as ffmpeg."""
        ...

    def capabilities(self) -> frozenset[Capability]:
        """What this editor can render."""
        ...

    def build(self, plan: EditPlan, workdir: Path) -> BuildResult:
        """Build `plan` in `workdir`; EditorCapabilityError if it needs what this can't do."""
        ...

    async def render(self, build: BuildResult, export: Export) -> RenderedExport:
        """Render `export` from `build` into its working folder; RenderError if it can't."""
        ...
