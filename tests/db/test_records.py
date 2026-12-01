"""Constraints on `artifacts`, `assets` and `productions.folder_number` (#22)."""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.contracts.asset import MediaKind as ContractMediaKind
from brstudio.db.models import (
    ArtifactRecord,
    Asset,
    Licence,
    MediaKind,
    Production,
    ProviderName,
)

pytestmark = pytest.mark.integration

SHA = "a" * 64


async def _production(session: AsyncSession, slug: str = "rings", number: int | None = 1) -> int:
    production = Production(slug=slug, title="Rings", target_minutes=1.5, folder_number=number)
    session.add(production)
    await session.flush()
    return production.id


def _asset(production_id: int, **overrides: object) -> Asset:
    fields: dict[str, object] = {
        "production_id": production_id,
        "kind": MediaKind.IMAGE,
        "path": "images/kf01.png",
        "sha256": SHA,
        "width": 1920,
        "height": 1080,
    }
    return Asset(**(fields | overrides))


def test_media_kind_matches_the_contract_enum() -> None:
    assert [m.value for m in MediaKind] == [m.value for m in ContractMediaKind]


async def test_production_folder_number_is_unique(db_session: AsyncSession) -> None:
    await _production(db_session, "rings", 1)

    with pytest.raises(IntegrityError, match="uq_productions_folder_number"):
        await _production(db_session, "moons", 1)


async def test_production_folder_number_must_be_positive(db_session: AsyncSession) -> None:
    with pytest.raises(IntegrityError, match="ck_productions_folder_number_positive"):
        await _production(db_session, "rings", 0)


async def test_artifact_version_is_unique_per_production_and_kind(
    db_session: AsyncSession,
) -> None:
    production_id = await _production(db_session)
    for _ in range(2):
        db_session.add(
            ArtifactRecord(
                production_id=production_id,
                kind="script",
                version=1,
                schema_version="1.0",
                path="script/script.v1.json",
                sha256=SHA,
            )
        )

    with pytest.raises(IntegrityError, match="uq_artifacts_version"):
        await db_session.flush()


@pytest.mark.parametrize("path", ["/etc/passwd", "../up.json", "script/../../up", "", "a//b"])
async def test_artifact_path_must_stay_inside_the_folder(
    db_session: AsyncSession, path: str
) -> None:
    production_id = await _production(db_session)
    db_session.add(
        ArtifactRecord(
            production_id=production_id,
            kind="script",
            version=1,
            schema_version="1.0",
            path=path,
            sha256=SHA,
        )
    )

    with pytest.raises(IntegrityError, match="ck_artifacts_path_relative"):
        await db_session.flush()


async def test_asset_rejects_a_hash_that_is_not_sha256_hex(db_session: AsyncSession) -> None:
    db_session.add(_asset(await _production(db_session), sha256="A" * 64))

    with pytest.raises(IntegrityError, match="ck_assets_sha256_hex"):
        await db_session.flush()


async def test_asset_path_must_stay_inside_the_folder(db_session: AsyncSession) -> None:
    db_session.add(_asset(await _production(db_session), path="../../etc/passwd"))

    with pytest.raises(IntegrityError, match="ck_assets_path_relative"):
        await db_session.flush()


async def test_asset_path_is_unique_per_production(db_session: AsyncSession) -> None:
    production_id = await _production(db_session)
    db_session.add_all([_asset(production_id), _asset(production_id)])

    with pytest.raises(IntegrityError, match="uq_assets_path"):
        await db_session.flush()


async def test_asset_needs_provider_and_model_together(db_session: AsyncSession) -> None:
    production_id = await _production(db_session)
    db_session.add(_asset(production_id, provider=ProviderName.HIGGSFIELD))

    with pytest.raises(IntegrityError, match="ck_assets_provider_with_model"):
        await db_session.flush()


async def test_assets_go_with_their_production(db_session: AsyncSession) -> None:
    production_id = await _production(db_session)
    db_session.add(_asset(production_id))
    await db_session.flush()

    production = await db_session.get(Production, production_id)
    await db_session.delete(production)
    await db_session.flush()

    assert (await db_session.scalars(select(Asset))).all() == []


async def test_licence_in_use_by_an_asset_cannot_be_deleted(db_session: AsyncSession) -> None:
    licence = Licence(
        provider=ProviderName.HIGGSFIELD,
        terms_url="https://higgsfield.ai/terms",
        terms_version="2026-10-23",
        commercial_ok=True,
    )
    db_session.add(licence)
    await db_session.flush()
    db_session.add(
        _asset(
            await _production(db_session),
            licence_id=licence.id,
            provider=ProviderName.HIGGSFIELD,
            model="higgsfield_image",
        )
    )
    await db_session.flush()

    await db_session.delete(licence)
    with pytest.raises(IntegrityError, match="fk_assets_licence_id_licences"):
        await db_session.flush()
