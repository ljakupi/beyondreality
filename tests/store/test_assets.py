from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.config.models import Provider
from brstudio.db.models import Licence, MediaKind, Production, ProviderName
from brstudio.errors import LibraryError, LibraryIntegrityError
from brstudio.providers.base import GeneratedMedia
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallReceipt
from brstudio.providers.licences import LicenceTerms
from brstudio.store.assets import AssetStore, MadeBy

pytestmark = pytest.mark.integration

TERMS = LicenceTerms(
    provider=Provider.HIGGSFIELD,
    terms_url="https://higgsfield.ai/terms-of-use",
    terms_version="2026-10-23",
    commercial_ok=True,
)
HIGGSFIELD = MadeBy(ProviderName.HIGGSFIELD, "higgsfield_image", prompt="rings at dusk")


def _media(
    library_root: Path, data: bytes = b"png bytes", *, licence: LicenceTerms | None = TERMS
) -> GeneratedMedia:
    cache = ResponseCache(library_root / "_cache")
    digest = cache.put_blob(data)
    blob = cache.blob_path(digest)
    assert blob is not None
    receipt = CallReceipt(
        "0" * 64, cached=False, cost_usd=Decimal(0), cost_source=None, call_id=None
    )
    return GeneratedMedia(blob, digest, receipt, licence, width=1920, height=1080)


def _store(db_session: AsyncSession, library_root: Path) -> AssetStore:
    return AssetStore(db_session, library_root)


async def test_asset_store_register_links_the_blob_under_its_readable_name(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    media = _media(library_root)

    asset = await _store(db_session, library_root).register(
        production, media, "images/kf01.png", HIGGSFIELD
    )

    linked = library_root / "0001-rings" / "images" / "kf01.png"
    assert linked.stat().st_ino == media.path.stat().st_ino
    assert (asset.path, asset.sha256, asset.kind) == (
        "images/kf01.png",
        media.sha256,
        MediaKind.IMAGE,
    )
    assert (asset.width, asset.height, asset.duration_s) == (1920, 1080, None)
    assert (asset.provider, asset.model, asset.prompt) == (
        ProviderName.HIGGSFIELD,
        "higgsfield_image",
        "rings at dusk",
    )


async def test_asset_store_register_records_the_generated_asset_licence(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    asset = await _store(db_session, library_root).register(
        production, _media(library_root), "images/kf01.png", HIGGSFIELD
    )

    licence = await db_session.get(Licence, asset.licence_id)
    assert licence is not None
    assert (licence.provider, licence.terms_url, licence.terms_version, licence.commercial_ok) == (
        ProviderName.HIGGSFIELD,
        TERMS.terms_url,
        TERMS.terms_version,
        True,
    )


async def test_asset_store_register_shares_one_licence_row_between_assets(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    first = await store.register(production, _media(library_root, b"a"), "images/a.png", HIGGSFIELD)
    second = await store.register(
        production, _media(library_root, b"b"), "images/b.png", HIGGSFIELD
    )

    assert first.licence_id == second.licence_id


async def test_asset_store_register_leaves_fake_media_without_a_licence(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    asset = await _store(db_session, library_root).register(
        production, _media(library_root, licence=None), "images/kf01.png"
    )

    assert (asset.licence_id, asset.provider, asset.model) == (None, None, None)


async def test_asset_store_register_again_reuses_the_same_file(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    media = _media(library_root)
    first = await store.register(production, media, "images/kf01.png", HIGGSFIELD)

    again = await store.register(production, media, "images/kf01.png", HIGGSFIELD)

    assert again.id == first.id


async def test_asset_store_register_refuses_a_name_holding_other_bytes(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    target = library_root / "0001-rings" / "images" / "kf01.png"
    target.write_bytes(b"someone else's file")

    with pytest.raises(LibraryError, match="already holds"):
        await _store(db_session, library_root).register(
            production, _media(library_root), "images/kf01.png", HIGGSFIELD
        )

    assert target.read_bytes() == b"someone else's file"


@pytest.mark.parametrize(
    "name", ["../../escape.png", "/tmp/abs.png", "images/../../x.png", "kf01.png", "nope/kf01.png"]
)
async def test_asset_store_register_refuses_a_name_outside_the_subfolders(
    db_session: AsyncSession, library_root: Path, production: Production, name: str
) -> None:
    with pytest.raises(LibraryError):
        await _store(db_session, library_root).register(
            production, _media(library_root), name, HIGGSFIELD
        )

    assert not (library_root.parent / "escape.png").exists()


async def test_asset_store_verify_accepts_an_unchanged_file(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    asset = await store.register(production, _media(library_root), "images/kf01.png", HIGGSFIELD)

    assert store.verify(production, asset) == library_root / "0001-rings" / "images" / "kf01.png"


async def test_asset_store_verify_detects_a_hash_mismatch(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    asset = await store.register(production, _media(library_root), "images/kf01.png", HIGGSFIELD)
    linked = library_root / "0001-rings" / asset.path
    linked.unlink()  # the blob is read-only; replace the name with other bytes
    linked.write_bytes(b"tampered")

    with pytest.raises(LibraryIntegrityError, match="SHA-256"):
        store.verify(production, asset)


async def test_asset_store_verify_detects_a_missing_file(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    asset = await store.register(production, _media(library_root), "images/kf01.png", HIGGSFIELD)
    (library_root / "0001-rings" / asset.path).unlink()

    with pytest.raises(LibraryIntegrityError, match="missing"):
        store.verify(production, asset)


@pytest.mark.parametrize(
    ("kind", "shape"),
    [(MediaKind.VIDEO, (1920, 1080, 5.0)), (MediaKind.AUDIO, (None, None, 12.5))],
)
async def test_asset_store_register_tells_the_media_kind_from_length_and_size(
    db_session: AsyncSession,
    library_root: Path,
    production: Production,
    kind: MediaKind,
    shape: tuple[int | None, int | None, float],
) -> None:
    width, height, duration_s = shape
    name = f"{kind.value}/{kind.value}.bin"  # the subfolders are named after the kinds
    media = replace(
        _media(library_root, name.encode()), width=width, height=height, duration_s=duration_s
    )

    asset = await _store(db_session, library_root).register(production, media, name)

    assert (asset.kind, asset.duration_s, asset.width) == (kind, duration_s, width)


async def test_asset_store_count_counts_the_production_assets(
    db_session: AsyncSession, library_root: Path, production: Production
) -> None:
    store = _store(db_session, library_root)
    for name in ("images/a.png", "images/b.png"):
        await store.register(production, _media(library_root, name.encode()), name, HIGGSFIELD)

    assert await store.count(production) == 2
