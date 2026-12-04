"""Start a production: its idea and production rows, and its numbered library folder."""

import re
import shutil
import unicodedata
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import Idea, IdeaStatus, Pillar, Production
from brstudio.db.productions import find_production, lock_production
from brstudio.errors import LibraryError
from brstudio.library import (
    check_slug,
    create_production_folder,
    folder_number,
    numbered_folder_name,
)
from brstudio.logging import get_logger
from brstudio.providers.ledger import CostLedger

MAX_SLUG = 120  # productions.slug is VARCHAR(120)
_NOT_ALNUM = re.compile(r"[^a-z0-9]+")


def slugify(topic: str) -> str:
    """A slug from a topic: ASCII letters and digits, lowercased, runs of anything else as `-`."""
    ascii_text = unicodedata.normalize("NFKD", topic).encode("ascii", "ignore").decode("ascii")
    slug = _NOT_ALNUM.sub("-", ascii_text.lower()).strip("-")
    slug = slug[:MAX_SLUG].rstrip("-")
    if not slug:
        raise LibraryError(f"can't make a slug from {topic!r}; give one with --slug")
    return slug


def production_folder(library_root: Path, production: Production) -> Path:
    """Where a production's files are: `library_root/NNNN-<slug>/`, from its row."""
    if production.folder_number is None:
        raise LibraryError(f"production {production.slug!r} has no library folder")
    # The slug column has no CHECK, so a row's slug is checked before it becomes a path.
    slug = check_slug(production.slug)
    return library_root / numbered_folder_name(production.folder_number, slug)


@dataclass(frozen=True, slots=True)
class NewProduction:
    """What `br new` or `br run` asks for. `slug` defaults to one made from the title. `look` is
    the brand-bible look asked for (`--look`); None leaves an existing production's look as it is
    and gives a new one the bible's default. `budget_usd` (`--budget`) sets a new production's
    budget, or changes an existing one's."""

    title: str
    target_minutes: float
    pillar: Pillar = Pillar.SCIENCE
    slug: str | None = None
    look: str | None = None
    budget_usd: Decimal | None = None  # None keeps the column default ($20) or the current budget


def production_slug(new: NewProduction) -> str:
    """The slug `new` names: its own, checked, or one made from the title."""
    return check_slug(new.slug) if new.slug is not None else slugify(new.title)


async def create_production(
    session: AsyncSession, library_root: Path, new: NewProduction
) -> Production:
    """Create the idea, the production and its numbered folder, and commit.

    The folder comes first, so the row stores the number it was given. If the rows can't be
    committed, the folder is removed again. The number is above both the highest folder on
    disk and the highest the database holds, so a deleted folder never frees a number.
    """
    slug = production_slug(new)
    if await find_production(session, slug) is not None:
        raise LibraryError(f"a production with slug {slug!r} already exists")
    highest = await session.scalar(select(func.max(Production.folder_number)))
    folder = create_production_folder(library_root, slug, at_least=(highest or 0) + 1)
    try:
        idea = Idea(title=new.title, pillar=new.pillar, status=IdeaStatus.IN_PRODUCTION)
        session.add(idea)
        await session.flush()
        production = Production(
            idea_id=idea.id,
            slug=slug,
            title=new.title,
            target_minutes=new.target_minutes,
            folder_number=folder_number(folder),
            look=new.look,
        )
        if new.budget_usd is not None:
            production.budget_usd = new.budget_usd
        session.add(production)
        await session.commit()
    except BaseException as error:
        await session.rollback()
        shutil.rmtree(folder, ignore_errors=True)
        if _violates(error, "uq_productions_slug"):  # another run took the slug after our check
            raise LibraryError(f"a production with slug {slug!r} already exists") from error
        raise
    get_logger().info("production.created", production_id=production.id, folder=str(folder))
    return production


async def find_or_create_production(
    session: AsyncSession, library_root: Path, new: NewProduction, *, default_look: str
) -> tuple[Production, bool]:
    """The production `new` names, created if it doesn't exist; True when it was just created.

    `br run` calls this, so running the same topic again picks up its production (ADR 0019).
    A slug that already belongs to another topic, length, pillar or look is refused, not reused.
    The production keeps the look it was made in (ADR 0032): a new one gets `new.look` or
    `default_look`, and one without a look yet (made by `br new`) gets it now.
    """
    slug = production_slug(new)
    existing = await find_production(session, slug)
    if existing is None:
        looked = replace(new, look=new.look or default_look)
        return await create_production(session, library_root, looked), True
    _check_same_request(existing, new)
    # A production whose idea was deleted (idea_id is SET NULL) has no pillar left to compare.
    idea = await session.get(Idea, existing.idea_id) if existing.idea_id is not None else None
    if idea is not None and idea.pillar != new.pillar:
        raise LibraryError(
            f"production {slug!r} is {idea.pillar}, not {new.pillar}; run it with "
            f"--pillar {idea.pillar} or give another --slug"
        )
    if existing.look is None:
        existing.look = new.look or default_look
        await session.commit()
    if new.budget_usd is not None and new.budget_usd != existing.budget_usd:
        await set_budget(session, existing, new.budget_usd)
    return existing, False


async def set_budget(session: AsyncSession, production: Production, budget_usd: Decimal) -> None:
    """Change `production`'s budget (red line 5), and commit. A budget below what the ledger says
    is already spent is refused, since every later call would be refused anyway. The production
    is locked first, as a budget reservation locks it (ADR 0010), so no call can reserve between
    reading the spend and writing the budget."""
    locked = await lock_production(session, production.id)
    if locked is None:
        raise LibraryError(f"production {production.slug!r} no longer exists")
    spent = await CostLedger(session).spent(production.id)
    if budget_usd < spent:
        problem = (
            f"${spent:.4f} is already spent on {locked.slug!r}, so its budget can't go below "
            f"that (asked for ${budget_usd:.4f})"
        )
        await session.rollback()  # releases the lock
        raise LibraryError(problem)
    locked.budget_usd = production.budget_usd = budget_usd
    await session.commit()
    get_logger().info(
        "production.budget_set", production_id=production.id, budget_usd=str(budget_usd)
    )


def _check_same_request(existing: Production, new: NewProduction) -> None:
    """Refuse `new` if it asks the existing production's slug for another topic, length or look."""
    slug = existing.slug
    if existing.title != new.title:
        raise LibraryError(
            f"production {slug!r} is about {existing.title!r}; give this topic another --slug"
        )
    if existing.target_minutes != new.target_minutes:
        raise LibraryError(
            f"production {slug!r} is {existing.target_minutes:g} minutes, not "
            f"{new.target_minutes:g}; run it with --minutes {existing.target_minutes:g} "
            "or give another --slug"
        )
    if new.look is not None and existing.look is not None and existing.look != new.look:
        raise LibraryError(
            f"production {slug!r} was made in the {existing.look} look, not {new.look}; run it "
            f"without --look (or with --look {existing.look}) or give another --slug"
        )


def _violates(error: BaseException, constraint: str) -> bool:
    """Whether `error` is the database refusing a row because of `constraint`."""
    if not isinstance(error, IntegrityError):
        return False
    diag = getattr(error.orig, "diag", None)
    return getattr(diag, "constraint_name", None) == constraint
