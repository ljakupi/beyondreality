"""The linear stage runner: each stage in order, gated, with its artifact saved as it passes.

A stage whose artifact the production already has is skipped, and the saved artifact is passed
on, so running a production again makes no new provider calls for the stages it finished
(ADR 0019). Retries with feedback, fallbacks and `stage_runs` arrive in M5 (#35-#37); until
then a failed gate stops the run.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.config.gates import GatesConfig
from brstudio.contracts.base import Artifact
from brstudio.contracts.brand import BrandBible
from brstudio.db.models import ArtifactRecord, Production
from brstudio.errors import StageGateError
from brstudio.providers.base import Providers
from brstudio.stages.base import Attempt, ProductionBrief, StageContext, Upstream
from brstudio.store.artifacts import ArtifactStore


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

    async def attempt(self, ctx: StageContext, upstream: Upstream) -> Attempt:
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


@dataclass(frozen=True, slots=True)
class RunSetup:
    """What a run's stages work with: the database, the library, providers and config."""

    sessions: async_sessionmaker[AsyncSession]
    library_root: Path
    providers: Providers
    brand: BrandBible
    gates: GatesConfig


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
        ctx = self._context(production, stage)
        saved = await self._saved(production, stage.output)
        if saved is not None:
            artifact, record = saved
            ctx.log.info("stage.reused", kind=record.kind, version=record.version)
            return artifact, _outcome(stage, record, reused=True)
        if ctx.gate.autonomy.needs_human:
            # No approvals table yet (M9), so an L0 gate can never pass here (red line 4).
            note = f"{stage.name} is an L0 stage: it needs a human approval, which arrives in M9"
            raise StageGateError(stage.name, (note,), escalate=True)
        ctx.log.info("stage.started")
        attempt = await stage.attempt(ctx, upstream)
        if not attempt.gate.passed:
            ctx.log.warning("stage.gate_failed", feedback=list(attempt.gate.feedback))
            raise StageGateError(stage.name, attempt.gate.feedback, escalate=attempt.gate.escalate)
        record = await self._save(production, attempt.artifact)
        ctx.log.info("stage.passed", kind=record.kind, version=record.version, path=record.path)
        return attempt.artifact, _outcome(stage, record, reused=False)

    def _context(self, production: Production, stage: RunnableStage) -> StageContext:
        brief = ProductionBrief(
            id=production.id,
            slug=production.slug,
            title=production.title,
            target_minutes=production.target_minutes,
        )
        return StageContext(
            production=brief,
            stage=stage.name,
            providers=self._setup.providers,
            brand=self._setup.brand,
            gate=self._setup.gates.stage(stage.name),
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
            artifact = await store.load_latest(production, model)
        if artifact is None:  # deleted between the two reads; run the stage instead
            return None
        return artifact, record

    async def _save(self, production: Production, artifact: Artifact) -> ArtifactRecord:
        async with self._setup.sessions() as session:
            store = ArtifactStore(session, self._setup.library_root)
            record = await store.save(production, artifact)
            await session.commit()
        return record


def _outcome(stage: RunnableStage, record: ArtifactRecord, *, reused: bool) -> StageOutcome:
    return StageOutcome(stage.name, record.kind, record.version, record.path, reused)
