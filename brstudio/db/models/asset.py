"""`assets`: every generated or derived media file of a production, with its licence."""

from sqlalchemy import CheckConstraint, Double, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from brstudio.db.models.base import (
    RELATIVE_PATH_CHECK,
    SHA256_HEX_CHECK,
    Base,
    IdMixin,
    JsonObject,
    TimestampMixin,
    str_enum,
)
from brstudio.db.models.enums import MediaKind, ProviderName


class Asset(IdMixin, TimestampMixin, Base):
    """A media file under a readable name in a production folder (a hard link to its cache
    blob), its SHA-256, who made it, and the terms it was made under."""

    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("production_id", "path", name="uq_assets_path"),
        CheckConstraint(SHA256_HEX_CHECK, name="sha256_hex"),
        CheckConstraint(RELATIVE_PATH_CHECK, name="path_relative"),
        CheckConstraint("duration_s > 0", name="duration_s_positive"),
        CheckConstraint("(width IS NULL) = (height IS NULL)", name="resolution_complete"),
        CheckConstraint("width > 0 AND height > 0", name="resolution_positive"),
        CheckConstraint("fps > 0", name="fps_positive"),
        CheckConstraint("(provider IS NULL) = (model IS NULL)", name="provider_with_model"),
    )

    # CASCADE: the rows go with their production. The files stay in the cache (ADR 0012).
    production_id: Mapped[int] = mapped_column(
        ForeignKey("productions.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[MediaKind] = mapped_column(str_enum(MediaKind, "media_kind"))
    # Both null for files our own code makes (renders, reframes).
    provider: Mapped[ProviderName | None] = mapped_column(str_enum(ProviderName, "provider_name"))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt: Mapped[str | None] = mapped_column(Text)
    params: Mapped[JsonObject] = mapped_column(server_default=text("'{}'::jsonb"))
    path: Mapped[str] = mapped_column(Text)  # relative to the production's folder
    sha256: Mapped[str] = mapped_column(String(64))
    duration_s: Mapped[float | None] = mapped_column(Double)
    width: Mapped[int | None]
    height: Mapped[int | None]
    fps: Mapped[float | None] = mapped_column(Double)
    qc_score: Mapped[float | None] = mapped_column(Double)
    # Null for media without provider terms (fakes, our own renders), which can't be published.
    # RESTRICT: terms an asset was made under can't vanish while the asset exists.
    licence_id: Mapped[int | None] = mapped_column(
        ForeignKey("licences.id", ondelete="RESTRICT"), index=True
    )
