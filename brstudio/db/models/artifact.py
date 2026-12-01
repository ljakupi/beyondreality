"""`artifacts`: each saved version of a production's structured outputs (script, storyboard...)."""

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from brstudio.db.models.base import (
    RELATIVE_PATH_CHECK,
    SHA256_HEX_CHECK,
    Base,
    IdMixin,
    TimestampMixin,
)


class ArtifactRecord(IdMixin, TimestampMixin, Base):
    """One saved version of one artifact kind: the JSON file's path in the production folder
    and its SHA-256. Named apart from `contracts.base.Artifact`, the model it records."""

    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("production_id", "kind", "version", name="uq_artifacts_version"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint(SHA256_HEX_CHECK, name="sha256_hex"),
        CheckConstraint(RELATIVE_PATH_CHECK, name="path_relative"),
    )

    # CASCADE: an artifact means nothing without its production.
    production_id: Mapped[int] = mapped_column(
        ForeignKey("productions.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(64))  # the contract registry's key
    version: Mapped[int]  # 1, 2, ... per production and kind
    schema_version: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(Text)  # relative to the production's folder
    sha256: Mapped[str] = mapped_column(String(64))
