"""The linear stage runner: each stage in order, gated, with its artifact saved as it passes.

A stage whose artifact the production already has is skipped, and the saved artifact is passed
on, so running a production again makes no new provider calls for the stages it finished
(ADR 0019). Media a stage made (`Made`) is registered as assets, the files it derived are
written, and the files it left in its scratch folder are moved into place, when its artifact is
saved. Each stage that runs gets a scratch folder under `library/.scratch/`, on the library's
disk so the final rename is atomic, removed once the stage is done (ADR 0024). A failed gate
gets one retry with its feedback, if the stage's `max_attempts` allows it; full retry budgets,
fallbacks and `stage_runs` arrive in M5 (#35-#37).
"""

import asyncio
import shutil
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.config.gates import GatesConfig
from brstudio.config.models import ModelRegistry
from brstudio.contracts.base import Artifact
from brstudio.contracts.brand import BrandBible
from brstudio.db.models import ArtifactRecord, Production, ProviderName
from brstudio.errors import StageGateError
from brstudio.logging import get_logger
from brstudio.providers.base import Providers
from brstudio.stages.base import Attempt, NamedMedia, ProductionBrief, StageContext, Upstream
from brstudio.store.artifacts import ArtifactStore
from brstudio.store.assets import AssetStore, MadeBy
from brstudio.store.derived import place_derived, place_scratch
from brstudio.store.productions import production_folder

# The most attempts a stage gets until M5 brings full retry budgets (#37): one retry.
MAX_ATTEMPTS_UNTIL_M5 = 2
# Where stages' scratch folders go, under the library root.
SCRATCH_FOLDER = ".scratch"


class RunnableStage(Protocol):
    """What the runner needs of a stage: a `StageSpec` of any inputs and output."""

    @property
    def name(self) -> str:
        """The stage's name, its key in `gates.yaml`."""
        ...

    @property
    def output(self) -> type[Artifact]:
        """The contract the stage makes."""
        ...

    async def attempt(self, ctx: StageContext) -> Attempt:
        """Run the stage once and gate the result."""
        ...


@dataclass(frozen=True, slots=True)
class StageOutcome:
    """What one stage left in the production: an artifact version, made now or reused."""

    stage: str
    kind: str
    version: int
    path: str
    reused: bool
    artifact: Artifact


@dataclass(frozen=True, slots=True)
class RunSetup:
    """What a run's stages work with: the database, the library, providers and config.

    `offline` says the providers are the fakes, so the media they make has no licence.
    `brand_dir` is the brand bible's folder, which the files it names are relative to.
    """

    sessions: async_sessionmaker[AsyncSession]
    library_root: Path
    providers: Providers
    brand: BrandBible
    gates: GatesConfig
    registry: ModelRegistry
    offline: bool = False
    brand_dir: Path = Path("brand")


class StageRunner:
    """Runs stages for one production, with short sessions so no transaction spans a call."""

    def __init__(self, setup: RunSetup) -> None:
        self._setup = setup

    async def run(
        self, production: Production, stages: Sequence[RunnableStage]
    ) -> tuple[StageOutcome, ...]:
        """Run `stages` in order; a failed gate raises StageGateError and saves nothing."""
        upstream = Upstream()
        outcomes: list[StageOutcome] = []
        for stage in stages:
            artifact, outcome = await self._stage(production, stage, upstream)
            upstream = upstream.adding(artifact)
            outcomes.append(outcome)
        return tuple(outcomes)

    async def _stage(
        self, production: Production, stage: RunnableStage, upstream: Upstream
    ) -> tuple[Artifact, StageOutcome]:
        ctx = self._context(production, stage, upstream)
        if ctx.gate.autonomy.needs_human:
            # Checked before reuse too: no approvals table yet (M9), so an L0 stage's artifact
            # can't pass, nor be handed on, without a human (red line 4).
            note = f"{stage.name} is an L0 stage: it needs a human approval, which arrives in M9"
            raise StageGateError(stage.name, (note,), escalate=True)
        saved = await self._saved(production, stage.output)
        if saved is not None:
            artifact, record = saved
            ctx.log.info("stage.reused", kind=record.kind, version=record.version)
            return artifact, _outcome(stage, record, artifact, reused=True)
        with self._scratch(stage.name) as scratch:
            attempt = await self._attempt_until_passed(stage, replace(ctx, scratch=scratch))
            record = await self._save(production, attempt, scratch)
        ctx.log.info("stage.passed", kind=record.kind, version=record.version, path=record.path)
        return attempt.artifact, _outcome(stage, record, attempt.artifact, reused=False)

    async def _attempt_until_passed(self, stage: RunnableStage, ctx: StageContext) -> Attempt:
        """Run the stage; on a failed gate, retry with its feedback while attempts remain."""
        # Until M5's retry budgets (#37), a stage gets at most one retry.
        limit = min(ctx.gate.max_attempts, MAX_ATTEMPTS_UNTIL_M5)
        while True:
            ctx.log.info("stage.started")
            attempt = await stage.attempt(ctx)
            if attempt.gate.passed:
                return attempt
            feedback = attempt.gate.feedback
            ctx.log.warning("stage.gate_failed", feedback=list(feedback))
            if attempt.gate.escalate or ctx.attempt >= limit:
                raise StageGateError(stage.name, feedback, escalate=attempt.gate.escalate)
            ctx = replace(
                ctx,
                attempt=ctx.attempt + 1,
                feedback=feedback,
                previous=attempt.artifact,
                previous_media=attempt.media,
            )

    def _context(
        self, production: Production, stage: RunnableStage, upstream: Upstream
    ) -> StageContext:
        brief = ProductionBrief(
            id=production.id,
            slug=production.slug,
            title=production.title,
            target_minutes=production.target_minutes,
            folder=production_folder(self._setup.library_root, production),
            look=production.look,
        )
        return StageContext(
            production=brief,
            stage=stage.name,
            providers=self._setup.providers,
            brand=self._setup.brand,
            gate=self._setup.gates.stage(stage.name),
            registry=self._setup.registry,
            upstream=upstream,
            offline=self._setup.offline,
            brand_dir=self._setup.brand_dir,
        )

    async def _saved(
        self, production: Production, model: type[Artifact]
    ) -> tuple[Artifact, ArtifactRecord] | None:
        """The newest saved artifact of `model`'s kind, verified against its hash, or None."""
        async with self._setup.sessions() as session:
            store = ArtifactStore(session, self._setup.library_root)
            record = await store.latest(production, model.kind)
            if record is None:
                return None
            return store.load(production, record, model), record

    @contextmanager
    def _scratch(self, stage: str) -> Iterator[Path]:
        """A new scratch folder for `stage` on the library's disk, removed afterwards."""
        parent = self._setup.library_root / SCRATCH_FOLDER
        parent.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=f"{stage}-", dir=parent))
        try:
            yield folder
        finally:
            shutil.rmtree(folder, onexc=_log_cleanup_failure)

    async def _save(
        self, production: Production, attempt: Attempt, scratch: Path
    ) -> ArtifactRecord:
        """Save the artifact with the media it names and the files derived from it, in one
        transaction. Derived and scratch files are placed just before it: a failed save can
        leave one behind, which a later save of the same bytes accepts."""
        folder = production_folder(self._setup.library_root, production)
        for derived in attempt.files:
            place_derived(folder, derived.name, derived.data)
        for moved in attempt.moves:
            # Hashing a render reads the whole file: off the event loop.
            await asyncio.to_thread(place_scratch, folder, scratch, moved.name, moved.sha256)
        async with self._setup.sessions() as session:
            assets = AssetStore(session, self._setup.library_root)
            for named in attempt.media:
                await assets.register(production, named.media, named.name, self._made_by(named))
            store = ArtifactStore(session, self._setup.library_root)
            record = await store.save(production, attempt.artifact)
            await session.commit()
        return record

    def _made_by(self, named: NamedMedia) -> MadeBy | None:
        """The provider and model that made `named`; None for a fake's media (no licence)."""
        if named.media.licence is None:
            return None
        spec = self._setup.registry.get(named.model_key)
        return MadeBy(ProviderName(spec.provider), spec.model_id, prompt=named.prompt)


def _log_cleanup_failure(function: object, path: str, error: BaseException) -> None:
    """Warn that part of a scratch folder couldn't be removed; it's safe to delete by hand."""
    get_logger().warning("scratch.cleanup_failed", path=path, error=str(error))


def _outcome(
    stage: RunnableStage, record: ArtifactRecord, artifact: Artifact, *, reused: bool
) -> StageOutcome:
    return StageOutcome(stage.name, record.kind, record.version, record.path, reused, artifact)
