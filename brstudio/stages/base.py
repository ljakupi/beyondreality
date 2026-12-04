"""What every stage is built from: its context, its spec and the shared schema gate.

A stage module exposes `inputs()`, `run()` and `gate()` and binds them in a `StageSpec`. The
orchestrator runs specs in order and persists what they make; stages themselves never write
to the database or the library (.claude/rules/stages.md). A stage that makes media, or files
derived from it, returns them in a `Made`, for the runner to save with the artifact. A stage
that renders a large file writes it into `ctx.scratch` and names it in `Made.moves`; the runner
moves it into the production folder once the gate passes (ADR 0024).
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from pydantic import ValidationError
from structlog.typing import FilteringBoundLogger

from brstudio.config.gates import StageGate
from brstudio.config.models import ModelRegistry
from brstudio.contracts.base import Artifact, FileRef, validation_problems
from brstudio.contracts.brand import BrandBible, FilmLook
from brstudio.contracts.gate import GateResult
from brstudio.errors import StageInputError
from brstudio.hashing import sha256_hex
from brstudio.logging import get_logger
from brstudio.providers.base import GeneratedMedia, Providers


@dataclass(frozen=True, slots=True)
class ProductionBrief:
    """What a stage may know about its production: who it is, what it's asked to make, its
    library folder (`NNNN-<slug>/`), which a gate may read but a stage never writes, and the
    brand-bible look it's made in (None: the bible's default)."""

    id: int
    slug: str
    title: str
    target_minutes: float
    folder: Path
    look: str | None = None


class Upstream:
    """The artifacts earlier stages produced in this run, by kind, read-only."""

    def __init__(self, artifacts: Mapping[str, Artifact] | None = None) -> None:
        self._artifacts: Mapping[str, Artifact] = MappingProxyType(dict(artifacts or {}))

    def require[A: Artifact](self, model: type[A]) -> A:
        """The `model` an earlier stage made, or StageInputError if none did."""
        artifact = self._artifacts.get(model.kind)
        if not isinstance(artifact, model):
            raise StageInputError(f"no {model.kind} from an earlier stage in this run")
        return artifact

    def adding(self, artifact: Artifact) -> "Upstream":
        """A copy with `artifact` added (replacing any earlier one of its kind)."""
        return Upstream({**self._artifacts, artifact.kind: artifact})


@dataclass(frozen=True, slots=True)
class NamedMedia:
    """A file a stage made, and the name it takes in the production folder.

    `name` is library-relative, such as `audio/narration-ch1-1a2b3c4d.wav`, and is what the
    artifact refers to. `model_key` is the registry key of the model that made it; the runner
    records it as the asset's maker, unless the media is a fake's (it has no licence).
    """

    name: str
    media: GeneratedMedia
    model_key: str
    prompt: str | None = None


@dataclass(frozen=True, slots=True)
class DerivedFile:
    """A small file a stage computes from what it made, such as an alignment as JSON.

    `name` is library-relative, such as `audio/align-hook-1a2b3c4d.json`. No provider made it,
    so it has no `assets` row: the artifact names it by `ref`, and the runner writes it into the
    production folder when it saves that artifact (ADR 0023).
    """

    name: str
    data: bytes

    @property
    def sha256(self) -> str:
        """The SHA-256 of `data`."""
        return sha256_hex(self.data)

    @property
    def ref(self) -> FileRef:
        """How an artifact refers to this file: its name and hash."""
        return FileRef(path=self.name, sha256=self.sha256)


@dataclass(frozen=True, slots=True)
class ScratchFile:
    """A file a stage wrote into its scratch folder, to be moved into the production folder.

    `name` is library-relative, such as `renders/master-1a2b3c4d.mp4`, and is both where it sits
    under `ctx.scratch` and where it goes in the production folder. Too big to hold as bytes,
    like a render, it has no `assets` row: the artifact names it by `ref`, and the runner checks
    its hash and renames it into place when it saves that artifact (ADR 0024).
    """

    name: str
    sha256: str

    @property
    def ref(self) -> FileRef:
        """How an artifact refers to this file: its name and hash."""
        return FileRef(path=self.name, sha256=self.sha256)


@dataclass(frozen=True, slots=True)
class StageContext:
    """Everything one attempt of a stage works with. It holds no database session on purpose.

    `upstream` holds the earlier stages' artifacts, so a gate can check against them. On a
    retry, `feedback` is the failed gate's notes, `previous` what that attempt made and
    `previous_media` the files it made, so a stage can keep the parts that passed. `offline` is
    set when the providers are the fakes, whose media has no licence (ADR 0022). `brand_dir` is
    the brand bible's folder, which the files it names (such as the LUT) are relative to.
    `scratch` is a folder the runner made for this stage's attempts and removes after saving,
    on the library's disk; it's None where no runner made one (as in most stage tests).
    """

    production: ProductionBrief
    stage: str
    providers: Providers
    brand: BrandBible
    gate: StageGate
    registry: ModelRegistry
    upstream: Upstream = field(default_factory=Upstream)
    attempt: int = 1
    feedback: tuple[str, ...] = ()
    previous: Artifact | None = None
    previous_media: tuple[NamedMedia, ...] = ()
    offline: bool = False
    brand_dir: Path = Path("brand")
    scratch: Path | None = None

    @property
    def log(self) -> FilteringBoundLogger:
        """A logger bound to this production, stage and attempt."""
        return get_logger(production_id=self.production.id, stage=self.stage, attempt=self.attempt)

    @property
    def look_name(self) -> str:
        """The name of the look the production is made in: its own, or the bible's default."""
        return self.production.look or self.brand.default_look

    @property
    def look(self) -> FilmLook:
        """The look the production is made in, or StageInputError if the bible has no such look."""
        look = self.brand.looks.get(self.look_name)
        if look is None:
            known = ", ".join(sorted(self.brand.looks))
            raise StageInputError(
                f"the production is made in the {self.look_name} look, which the brand bible "
                f"doesn't have (it has: {known})"
            )
        return look

    def previous_as[A: Artifact](self, model: type[A]) -> A | None:
        """What the last attempt made, if this is a retry and it was a `model`."""
        return self.previous if isinstance(self.previous, model) else None


@dataclass(frozen=True, slots=True)
class Made[A: Artifact]:
    """What a stage that makes media returns: its artifact and the files the artifact names.

    The runner registers `media` as assets, writes `files` and moves `moves` out of the scratch
    folder when it saves the artifact, so the stage itself never writes to the library. Stages
    that make no files return the bare artifact instead (ADR 0020).
    """

    artifact: A
    media: tuple[NamedMedia, ...] = ()
    files: tuple[DerivedFile, ...] = ()
    moves: tuple[ScratchFile, ...] = ()


@dataclass(frozen=True, slots=True)
class Attempt:
    """What one attempt of a stage made, the files it made, and its gate's verdict."""

    artifact: Artifact
    gate: GateResult
    media: tuple[NamedMedia, ...] = ()
    files: tuple[DerivedFile, ...] = ()
    moves: tuple[ScratchFile, ...] = ()


@dataclass(frozen=True, slots=True)
class StageSpec[I, A: Artifact]:
    """One stage: its name (its `gates.yaml` key), what it makes and its three steps."""

    name: str
    output: type[A]
    inputs: Callable[[StageContext, Upstream], I]
    run: Callable[[StageContext, I], Awaitable[A | Made[A]]]
    gate: Callable[[StageContext, A], Awaitable[GateResult]]

    async def attempt(self, ctx: StageContext) -> Attempt:
        """Build the inputs from `ctx.upstream`, run the stage, then gate what it made."""
        made = await self.run(ctx, self.inputs(ctx, ctx.upstream))
        if not isinstance(made, Made):
            made = Made(made)
        verdict = await self.gate(ctx, made.artifact)
        return Attempt(made.artifact, verdict, made.media, made.files, made.moves)


def schema_gate(artifact: Artifact) -> GateResult:
    """The stub gate: pass if the artifact, as JSON, validates against its own contract."""
    model = type(artifact)
    try:
        model.model_validate_json(artifact.model_dump_json())
    except ValidationError as error:
        problems = tuple(f"schema: {p}" for p in validation_problems(error))
        return _gate(passed=False, score=0.0, feedback=problems)
    return _gate(passed=True, score=1.0, feedback=())


def _gate(*, passed: bool, score: float, feedback: tuple[str, ...]) -> GateResult:
    return GateResult(
        schema_version="1.0",
        passed=passed,
        scores={"schema_valid": score},
        feedback=feedback,
        escalate=False,
    )
