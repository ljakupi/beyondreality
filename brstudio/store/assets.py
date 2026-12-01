"""AssetStore: give generated media a readable name in its production folder, and a row.

The bytes stay in the content-addressed cache. The production folder gets a hard link under a
readable name (ADR 0012), and the `assets` row stores that path, the SHA-256 and the licence
the media was made under, captured in the same transaction as the row.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from brstudio.db.models import Asset, JsonObject, MediaKind, Production, ProviderName
from brstudio.errors import LibraryError, LibraryIntegrityError
from brstudio.hashing import sha256_file
from brstudio.library import PRODUCTION_SUBFOLDERS, link_into, safe_relative_path
from brstudio.logging import get_logger
from brstudio.providers.base import GeneratedMedia
from brstudio.providers.licences import LicenceRecorder
from brstudio.store.integrity import verify_file
from brstudio.store.productions import production_folder


@dataclass(frozen=True, slots=True)
class MadeBy:
    """Which provider and model made a file, and what they were asked for."""

    provider: ProviderName
    model: str
    prompt: str | None = None
    params: JsonObject = field(default_factory=dict)


class AssetStore:
    """Media files of productions. Works in the caller's session; the caller commits."""

    def __init__(self, session: AsyncSession, library_root: Path) -> None:
        self._session = session
        self._library_root = library_root

    async def register(
        self,
        production: Production,
        media: GeneratedMedia,
        name: str,
        made_by: MadeBy | None = None,
    ) -> Asset:
        """Link `media` at `name` (such as `video/sh01.mp4`) and record it with its licence.

        `made_by` is None for media without a provider (fakes, our own renders). Registering
        the same bytes at the same name again returns the existing row, so a resumed stage
        can repeat it. Other bytes already at that name are refused.
        """
        relative = _asset_path(name)
        existing = await self._session.scalar(
            select(Asset).where(Asset.production_id == production.id, Asset.path == str(relative))
        )
        if existing is not None and existing.sha256 != media.sha256:
            raise LibraryError(f"{name} already holds another asset in {production.slug!r}")
        target = production_folder(self._library_root, production) / relative
        created = _place(media, target)
        if existing is not None:
            return existing
        try:
            asset = await self._insert(production, media, relative, made_by)
        except BaseException:
            if created:
                target.unlink(missing_ok=True)
            raise
        get_logger().info("asset.registered", production_id=production.id, path=asset.path)
        return asset

    def verify(self, production: Production, asset: Asset) -> Path:
        """The asset's file, once it's known to still hash to its recorded SHA-256."""
        folder = production_folder(self._library_root, production)
        return verify_file(folder, asset.path, asset.sha256)

    async def list(self, production: Production) -> Sequence[Asset]:
        """Every asset of the production, by path."""
        rows = await self._session.scalars(
            select(Asset).where(Asset.production_id == production.id).order_by(Asset.path)
        )
        return rows.all()

    async def count(self, production: Production) -> int:
        """How many assets the production has."""
        total = await self._session.scalar(
            select(func.count()).select_from(Asset).where(Asset.production_id == production.id)
        )
        return total or 0

    async def _insert(
        self,
        production: Production,
        media: GeneratedMedia,
        relative: PurePosixPath,
        made_by: MadeBy | None,
    ) -> Asset:
        licence = None
        if media.licence is not None:
            licence = await LicenceRecorder(self._session).capture(media.licence)
        asset = Asset(
            production_id=production.id,
            kind=_media_kind(media),
            provider=made_by.provider if made_by else None,
            model=made_by.model if made_by else None,
            prompt=made_by.prompt if made_by else None,
            params=dict(made_by.params) if made_by else {},
            path=str(relative),
            sha256=media.sha256,
            duration_s=media.duration_s,
            width=media.width,
            height=media.height,
            licence_id=licence.id if licence else None,
        )
        self._session.add(asset)
        await self._session.flush()
        return asset


def _asset_path(name: str) -> PurePosixPath:
    """`name` as a path inside one of the production's subfolders."""
    relative = safe_relative_path(name)
    if len(relative.parts) < 2 or relative.parts[0] not in PRODUCTION_SUBFOLDERS:
        allowed = ", ".join(PRODUCTION_SUBFOLDERS)
        raise LibraryError(f"asset {name!r} must be a file inside one of: {allowed}")
    return relative


def _media_kind(media: GeneratedMedia) -> MediaKind:
    """Video has a length and a size, audio only a length, an image only a size."""
    sized = media.width is not None and media.height is not None
    timed = media.duration_s is not None
    if sized:
        return MediaKind.VIDEO if timed else MediaKind.IMAGE
    if timed:
        return MediaKind.AUDIO
    raise LibraryError(f"{media.path.name} has neither a length nor a size, so it isn't media")


def _place(media: GeneratedMedia, target: Path) -> bool:
    """Put the blob at `target` and check its bytes. True when this call created the name."""
    if target.exists():
        if sha256_file(target) != media.sha256:
            raise LibraryError(
                f"{target} already holds other bytes; library files are never replaced"
            )
        return False
    link_into(media.path, target)
    if sha256_file(target) != media.sha256:
        target.unlink()
        raise LibraryIntegrityError(f"cached blob {media.path} no longer matches {media.sha256}")
    return True
