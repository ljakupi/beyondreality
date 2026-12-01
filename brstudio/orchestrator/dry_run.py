"""`br run --dry-run`: run the pipeline on fakes priced like the real adapters, keeping nothing.

A dry run answers "what would this run cost?" without spending, and the live `br run` asks it
before it starts (ADR 0025). It runs the same stages on the fake providers, wrapped so each
request is priced with the real adapter's `estimate_cost` (`providers.priced`). A request whose
answer the real response cache already holds is planned at $0.

Nothing it does is kept:
- Every row it writes (a new production, artifacts, assets) is written in one transaction on
  one connection, rolled back at the end. Its sessions run in savepoints inside it.
- Its files go into a throwaway library root under `library/.scratch/`, removed at the end.
  An existing production's folder is linked into it first, so the stages it already saved are
  reused (ADR 0019) and cost nothing, as they would live.
"""

import shutil
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brstudio.config.gates import GatesConfig
from brstudio.config.models import ModelRegistry
from brstudio.contracts.brand import BrandBible
from brstudio.db.productions import find_production
from brstudio.library import link_into
from brstudio.logging import get_logger
from brstudio.orchestrator.run import PIPELINE, RunReport, run_production
from brstudio.orchestrator.runner import SCRATCH_FOLDER, RunnableStage, RunSetup
from brstudio.providers.cache import ResponseCache
from brstudio.providers.estimates import CallPlan, Estimators
from brstudio.providers.factory import CACHE_DIR
from brstudio.providers.fakes import fake_providers
from brstudio.providers.priced import Pricing, priced_providers
from brstudio.store.productions import NewProduction, production_folder, production_slug

DRY_RUN_PREFIX = "dry-run-"


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    """What a run reads besides the database: the library, brand bible, gates and models."""

    library_root: Path
    brand: BrandBible
    gates: GatesConfig
    registry: ModelRegistry
    brand_dir: Path = Path("brand")


@dataclass(frozen=True, slots=True)
class RunEstimate:
    """What a dry run found: the run it rehearsed (rolled back), and the calls it would make."""

    report: RunReport
    plan: CallPlan

    @property
    def stages_to_run(self) -> tuple[str, ...]:
        """The stages a live run would run; the others reuse a saved artifact."""
        return tuple(outcome.stage for outcome in self.report.outcomes if not outcome.reused)


async def estimate_run(
    engine: AsyncEngine,
    config: PipelineConfig,
    new: NewProduction,
    stages: Sequence[RunnableStage] = PIPELINE,
) -> RunEstimate:
    """Rehearse `br run` for `new` on priced fakes, and return what it would call and cost."""
    plan = CallPlan()
    real_cache = ResponseCache(config.library_root / CACHE_DIR)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            sessions = async_sessionmaker(
                bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
            )
            with _throwaway_library(config.library_root) as root:
                await _link_existing_folder(sessions, config.library_root, root, new)
                fakes = fake_providers(ResponseCache(root / CACHE_DIR)).providers()
                pricing = Pricing(plan, Estimators(config.registry), real_cache)
                setup = RunSetup(
                    sessions,
                    root,
                    priced_providers(fakes, pricing),
                    config.brand,
                    config.gates,
                    config.registry,
                    offline=True,
                    brand_dir=config.brand_dir,
                )
                report = await run_production(setup, new, stages)
        finally:
            await transaction.rollback()
    get_logger().info(
        "run.estimated", calls=len(plan.calls), estimate_usd=str(plan.total_usd), slug=new.slug
    )
    return RunEstimate(report, plan)


async def _link_existing_folder(
    sessions: async_sessionmaker[AsyncSession], library_root: Path, root: Path, new: NewProduction
) -> None:
    """Link the existing production's files into the throwaway library, if there is one."""
    async with sessions() as session:
        existing = await find_production(session, production_slug(new))
    if existing is None or existing.folder_number is None:
        return
    source = production_folder(library_root, existing)
    if source.is_dir():
        shutil.copytree(source, production_folder(root, existing), copy_function=_link)


def _link(source: str, target: str) -> None:
    """Hard-link a file into the throwaway library (library files are never changed in place)."""
    link_into(Path(source), Path(target))


@contextmanager
def _throwaway_library(library_root: Path) -> Iterator[Path]:
    """A new library root under `library/.scratch/`, on the library's disk, removed afterwards."""
    parent = library_root / SCRATCH_FOLDER
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=DRY_RUN_PREFIX, dir=parent))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)
