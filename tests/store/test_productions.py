from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import (
    CostSource,
    Idea,
    IdeaStatus,
    Pillar,
    Production,
    ProviderCallStatus,
    ProviderName,
)
from brstudio.errors import LibraryError
from brstudio.library import PRODUCTION_SUBFOLDERS
from brstudio.providers.ledger import CallRecord, CostLedger
from brstudio.store.productions import (
    NewProduction,
    create_production,
    find_or_create_production,
    production_folder,
    set_budget,
    slugify,
)

RINGS = "What if Earth had rings"
REALISM = "cinematic-realism"


@pytest.mark.parametrize(
    ("topic", "slug"),
    [
        (RINGS, "what-if-earth-had-rings"),
        ("  What If Earth Had Rings?! ", "what-if-earth-had-rings"),
        ("Café — Ångström's 2nd law", "cafe-angstrom-s-2nd-law"),
        ("../../etc/passwd", "etc-passwd"),
    ],
)
def test_slugify_makes_lowercase_hyphenated_words(topic: str, slug: str) -> None:
    assert slugify(topic) == slug


def test_slugify_caps_the_length_without_a_trailing_hyphen() -> None:
    slug = slugify("word " * 60)

    assert len(slug) <= 120
    assert not slug.endswith("-")


@pytest.mark.parametrize("topic", ["", "   ", "?!", "火星"])
def test_slugify_refuses_a_topic_without_letters_or_digits(topic: str) -> None:
    with pytest.raises(LibraryError, match="slug"):
        slugify(topic)


def test_production_folder_is_numbered_from_the_row(tmp_path: Path) -> None:
    production = Production(slug="rings", title="Rings", target_minutes=1.5, folder_number=7)

    assert production_folder(tmp_path, production) == tmp_path / "0007-rings"


def test_production_folder_refuses_a_production_without_one(tmp_path: Path) -> None:
    production = Production(slug="smoke-live-x", title="Smoke", target_minutes=1.0)

    with pytest.raises(LibraryError, match="no library folder"):
        production_folder(tmp_path, production)


@pytest.mark.integration
async def test_create_production_writes_rows_and_the_numbered_folder(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production = await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5))

    folder = tmp_path / "0001-what-if-earth-had-rings"
    assert sorted(p.name for p in folder.iterdir()) == sorted(PRODUCTION_SUBFOLDERS)
    assert (production.slug, production.folder_number) == ("what-if-earth-had-rings", 1)
    idea = await db_session.get(Idea, production.idea_id)
    assert idea is not None
    assert (idea.title, idea.pillar, idea.status) == (
        RINGS,
        Pillar.SCIENCE,
        IdeaStatus.IN_PRODUCTION,
    )


@pytest.mark.integration
async def test_create_production_uses_the_slug_given(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production = await create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5, slug="rings")
    )

    assert production_folder(tmp_path, production) == tmp_path / "0001-rings"


@pytest.mark.integration
@pytest.mark.parametrize("slug", ["../up", "/abs", "Rings", "a/b"])
async def test_create_production_refuses_a_bad_slug(
    db_session: AsyncSession, tmp_path: Path, slug: str
) -> None:
    with pytest.raises(LibraryError, match="slug"):
        await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5, slug=slug))

    assert list(tmp_path.iterdir()) == []


@pytest.mark.integration
async def test_create_production_refuses_a_taken_slug_and_leaves_no_folder(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5))

    with pytest.raises(LibraryError, match="already exists"):
        await create_production(db_session, tmp_path, NewProduction(RINGS, 2.0, Pillar.FUTURE))

    assert [p.name for p in tmp_path.iterdir() if not p.name.startswith(".")] == [
        "0001-what-if-earth-had-rings"
    ]


@pytest.mark.integration
async def test_create_production_skips_numbers_the_database_holds(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    db_session.add(Production(slug="old", title="Old", target_minutes=1.0, folder_number=5))
    await db_session.flush()

    production = await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5))

    assert production.folder_number == 6
    assert (tmp_path / "0006-what-if-earth-had-rings").is_dir()


@pytest.mark.integration
async def test_create_production_removes_the_folder_when_the_rows_fail(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    with pytest.raises(IntegrityError, match="target_minutes_positive"):
        await create_production(db_session, tmp_path, NewProduction(RINGS, 0.0))

    assert [p for p in tmp_path.iterdir() if not p.name.startswith(".")] == []
    assert (await db_session.scalars(select(Production))).all() == []


@pytest.mark.parametrize("slug", ["../escape", "a/b", "/abs"])
def test_production_folder_refuses_a_row_with_a_bad_slug(tmp_path: Path, slug: str) -> None:
    production = Production(slug=slug, title="Bad", target_minutes=1.0, folder_number=1)

    with pytest.raises(LibraryError, match="slug"):
        production_folder(tmp_path, production)


@pytest.mark.integration
async def test_create_production_reports_a_slug_taken_at_commit_as_already_existing(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add(Production(slug="rings", title="Rings", target_minutes=1.0))
    await db_session.flush()

    async def not_found(session: AsyncSession, slug: str) -> None:
        return None  # another `br new` committed the slug after our check

    monkeypatch.setattr("brstudio.store.productions.find_production", not_found)

    with pytest.raises(LibraryError, match="already exists"):
        await create_production(db_session, tmp_path, NewProduction("Rings", 1.5, slug="rings"))

    assert [p for p in tmp_path.iterdir() if not p.name.startswith(".")] == []


@pytest.mark.integration
async def test_find_or_create_production_creates_one_for_a_new_topic(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production, created = await find_or_create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5), default_look=REALISM
    )

    assert (production.slug, production.folder_number, created) == (
        "what-if-earth-had-rings",
        1,
        True,
    )


@pytest.mark.integration
async def test_find_or_create_production_reuses_the_production_of_the_same_topic(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    first = await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5))

    again, created = await find_or_create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5), default_look=REALISM
    )

    assert (again.id, created) == (first.id, False)


@pytest.mark.integration
async def test_find_or_create_production_records_the_look_asked_for(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production, _ = await find_or_create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5, look="luminous-flat"), default_look=REALISM
    )

    assert production.look == "luminous-flat"


@pytest.mark.integration
async def test_find_or_create_production_records_the_default_look_without_one(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production, _ = await find_or_create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5), default_look=REALISM
    )

    assert production.look == REALISM


@pytest.mark.integration
async def test_find_or_create_production_keeps_the_productions_look_on_a_rerun(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await find_or_create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5, look="luminous-flat"), default_look=REALISM
    )

    again, _ = await find_or_create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5), default_look=REALISM
    )

    assert again.look == "luminous-flat"


@pytest.mark.integration
async def test_find_or_create_production_gives_a_production_without_a_look_one(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    first = await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5))  # `br new`

    again, _ = await find_or_create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5), default_look=REALISM
    )
    await db_session.refresh(first)

    assert (again.look, first.look) == (REALISM, REALISM)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("new", "problem"),
    [
        pytest.param(NewProduction(RINGS, 2.0), "1.5 minutes, not 2", id="other-length"),
        pytest.param(
            NewProduction("Rings of Earth", 1.5, slug="what-if-earth-had-rings"),
            "is about 'What if Earth had rings'",
            id="other-topic",
        ),
        pytest.param(
            NewProduction(RINGS, 1.5, Pillar.HISTORY), "science, not history", id="other-pillar"
        ),
        pytest.param(
            NewProduction(RINGS, 1.5, look="luminous-flat"),
            "made in the cinematic-realism look, not luminous-flat",
            id="other-look",
        ),
    ],
)
async def test_find_or_create_production_refuses_a_slug_taken_by_another_request(
    db_session: AsyncSession, tmp_path: Path, new: NewProduction, problem: str
) -> None:
    await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5, look=REALISM))

    with pytest.raises(LibraryError, match=problem):
        await find_or_create_production(db_session, tmp_path, new, default_look=REALISM)


async def _spend(session: AsyncSession, production: Production, usd: str) -> None:
    """Record a succeeded call of `usd` against `production`."""
    call = CallRecord(
        provider=ProviderName.HIGGSFIELD,
        model="kling-video/v4.0/image-to-video",
        request_hash="c" * 64,
        status=ProviderCallStatus.SUCCEEDED,
        cost_usd=Decimal(usd),
        cost_source=CostSource.ESTIMATE,
        production_id=production.id,
    )
    await CostLedger(session).record(call)
    await session.commit()


@pytest.mark.integration
async def test_create_production_takes_the_budget_asked_for(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    new = NewProduction(RINGS, 0.5, budget_usd=Decimal("35.5"))

    production = await create_production(db_session, tmp_path, new)

    assert production.budget_usd == Decimal("35.5000")


@pytest.mark.integration
async def test_create_production_keeps_the_default_budget_without_one(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production = await create_production(db_session, tmp_path, NewProduction(RINGS, 0.5))
    await db_session.refresh(production)

    assert production.budget_usd == Decimal(20)


@pytest.mark.integration
async def test_find_or_create_production_changes_an_existing_productions_budget(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await create_production(db_session, tmp_path, NewProduction(RINGS, 1.5, look=REALISM))

    again, _ = await find_or_create_production(
        db_session,
        tmp_path,
        NewProduction(RINGS, 1.5, budget_usd=Decimal(40)),
        default_look=REALISM,
    )

    assert again.budget_usd == Decimal(40)


@pytest.mark.integration
async def test_set_budget_accepts_exactly_what_is_spent(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production = await create_production(db_session, tmp_path, NewProduction(RINGS, 0.5))
    await _spend(db_session, production, "6.9811")

    await set_budget(db_session, production, Decimal("6.9811"))

    assert production.budget_usd == Decimal("6.9811")


@pytest.mark.integration
async def test_set_budget_refuses_less_than_is_spent_naming_the_amount(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production = await create_production(db_session, tmp_path, NewProduction(RINGS, 0.5))
    await _spend(db_session, production, "6.9811")

    with pytest.raises(LibraryError, match=r"\$6\.9811 is already spent.*asked for \$5\.0000"):
        await set_budget(db_session, production, Decimal(5))

    await db_session.refresh(production)
    assert production.budget_usd == Decimal(20)


@pytest.mark.integration
async def test_find_or_create_production_refuses_a_budget_below_the_spend(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    production = await create_production(
        db_session, tmp_path, NewProduction(RINGS, 1.5, look=REALISM)
    )
    await _spend(db_session, production, "3")

    with pytest.raises(LibraryError, match=r"\$3\.0000 is already spent"):
        await find_or_create_production(
            db_session,
            tmp_path,
            NewProduction(RINGS, 1.5, budget_usd=Decimal(2)),
            default_look=REALISM,
        )
