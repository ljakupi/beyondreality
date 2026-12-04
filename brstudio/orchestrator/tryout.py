"""`br try still|clip`: one paid still or clip through the providers, for style frames and
model shoot-outs (#144).

A one-off generation is priced first with the real adapter's pure `estimate_cost`, as the dry
run prices a run (ADR 0025). The estimate also refuses a request the adapter would refuse (a
reference on a model that takes none, an unreadable file, an end frame on a model without one)
before anything is sent. The call itself goes through the providers like any stage's, so the
response cache, the cost ledger and the budget check all apply. It's recorded under a named
production (`try` by default, made on first use), whose file is registered as an asset in its
numbered folder.
"""

from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brstudio.config.models import ModelRegistry
from brstudio.db.models import Production, ProviderName
from brstudio.db.productions import find_production
from brstudio.logging import get_logger
from brstudio.media.image import image_suffix
from brstudio.providers.base import GeneratedMedia, ImageRequest, Providers, VideoRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.estimates import CallPlan, Capability, Estimators, PlannedCall
from brstudio.providers.ledger import CostLedger, LedgerSummary
from brstudio.store.assets import AssetStore, MadeBy
from brstudio.store.productions import (
    NewProduction,
    create_production,
    production_folder,
    set_budget,
)

type TryRequest = ImageRequest | VideoRequest

DEFAULT_SLUG = "try"
TRY_TITLE = "One-off generations (br try)"
# The productions table needs a target length; a production of one-off tests has none.
TRY_MINUTES = 1.0


def estimate_try(registry: ModelRegistry, cache: ResponseCache, request: TryRequest) -> PlannedCall:
    """What `request` would cost, $0 if the response cache holds its answer. Raises the typed
    error the real adapter would raise for a request it refuses (`priced.REFUSALS`)."""
    estimators = Estimators(registry)
    if isinstance(request, ImageRequest):
        return CallPlan().add(Capability.IMAGE, estimators.image(request), cache)
    return CallPlan().add(Capability.VIDEO, estimators.video(request), cache)


@dataclass(frozen=True, slots=True)
class TryResult:
    """What a one-off generation made: its production, the file and the ledger around it."""

    production: Production
    name: str  # library-relative, such as images/try-1a2b3c4d.png
    path: Path
    media: GeneratedMedia
    before: LedgerSummary
    after: LedgerSummary

    @property
    def cost_usd(self) -> Decimal:
        """What the call cost (nothing for a cache hit or a fake)."""
        return self.after.total_usd - self.before.total_usd


@dataclass(frozen=True, slots=True)
class TrySetup:
    """What a one-off generation works with: the database, library, providers and registry."""

    sessions: async_sessionmaker[AsyncSession]
    library_root: Path
    providers: Providers
    registry: ModelRegistry


async def run_try(
    setup: TrySetup, request: TryRequest, *, slug: str = DEFAULT_SLUG, budget: Decimal | None = None
) -> TryResult:
    """Make `request` under the production `slug` (made on first use, with `budget`), and
    register the file it made in that production's folder."""
    async with setup.sessions() as session:
        production = await try_production(session, setup.library_root, slug, budget)
        before = await CostLedger(session).summary(production.id)
    sent = replace(request, production_id=production.id)
    if isinstance(sent, ImageRequest):
        media = await setup.providers.image.generate(sent)
        name = f"images/try-{media.sha256[:8]}{image_suffix(media.path)}"
    else:
        media = await setup.providers.video.generate(sent)
        name = f"video/try-{media.sha256[:8]}.mp4"
    async with setup.sessions() as session:
        made_by = _made_by(setup.registry, sent.model_key, media, sent.prompt)
        await AssetStore(session, setup.library_root).register(production, media, name, made_by)
        await session.commit()
        after = await CostLedger(session).summary(production.id)
    path = production_folder(setup.library_root, production) / name
    get_logger().info("try.made", production_id=production.id, path=name, model=sent.model_key)
    return TryResult(production, name, path, media, before, after)


async def try_production(
    session: AsyncSession, library_root: Path, slug: str, budget: Decimal | None
) -> Production:
    """The production `slug` names, made on first use; `budget` sets or changes its budget."""
    existing = await find_production(session, slug)
    if existing is None:
        new = NewProduction(TRY_TITLE, TRY_MINUTES, slug=slug, budget_usd=budget)
        return await create_production(session, library_root, new)
    if budget is not None and budget != existing.budget_usd:
        await set_budget(session, existing, budget)
    return existing


def _made_by(
    registry: ModelRegistry, model_key: str, media: GeneratedMedia, prompt: str
) -> MadeBy | None:
    """The provider and model that made `media`; None for a fake's media (it has no licence)."""
    if media.licence is None:
        return None
    spec = registry.get(model_key)
    return MadeBy(ProviderName(spec.provider), spec.model_id, prompt=prompt)
