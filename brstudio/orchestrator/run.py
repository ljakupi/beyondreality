"""`br run`: find or start a production, run the pipeline's stages, and report what it cost."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from brstudio.config.gates import GatesConfig
from brstudio.config.models import ModelRegistry
from brstudio.contracts.brand import BrandBible
from brstudio.db.models import Production
from brstudio.logging import get_logger
from brstudio.orchestrator.runner import RunnableStage, RunSetup, StageOutcome, StageRunner
from brstudio.providers.ledger import CostLedger, LedgerSummary
from brstudio.stages import assembly, edit_plan, music, narration, script, storyboard, visuals
from brstudio.store.productions import NewProduction, find_or_create_production

# The stages `br run` runs, in order. Each M3 issue (#24-#29) adds the next one.
PIPELINE: tuple[RunnableStage, ...] = (
    script.STAGE,
    storyboard.STAGE,
    narration.STAGE,
    visuals.STAGE,
    music.STAGE,
    edit_plan.STAGE,
    assembly.STAGE,
)


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    """What a run reads besides the database: the library, brand bible, gates and models."""

    library_root: Path
    brand: BrandBible
    gates: GatesConfig
    registry: ModelRegistry
    brand_dir: Path = Path("brand")


@dataclass(frozen=True, slots=True)
class RunReport:
    """What a run did: the production, each stage's artifact, and the ledger before and after."""

    production: Production
    created: bool
    outcomes: tuple[StageOutcome, ...]
    before: LedgerSummary
    after: LedgerSummary

    @property
    def run_calls(self) -> int:
        """Provider calls this run recorded in the ledger (cache hits and fakes record none)."""
        return self.after.calls - self.before.calls

    @property
    def run_cost_usd(self) -> Decimal:
        """What this run's calls cost."""
        return self.after.total_usd - self.before.total_usd


async def run_production(
    setup: RunSetup, new: NewProduction, stages: Sequence[RunnableStage] = PIPELINE
) -> RunReport:
    """Run `stages` for the production `new` names, starting it if it doesn't exist yet.

    Every stage's `gates.yaml` entry is looked up first, so a missing one fails before a
    production is created.
    """
    for stage in stages:
        setup.gates.stage(stage.name)
    async with setup.sessions() as session:
        production, created = await find_or_create_production(session, setup.library_root, new)
        before = await CostLedger(session).summary(production.id)
    get_logger().info(
        "run.started", production_id=production.id, slug=production.slug, created=created
    )
    outcomes = await StageRunner(setup).run(production, stages)
    async with setup.sessions() as session:
        after = await CostLedger(session).summary(production.id)
    return RunReport(production, created, outcomes, before, after)
