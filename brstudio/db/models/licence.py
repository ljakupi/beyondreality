"""`licences`: a provider's terms as they were when an asset was generated."""

from datetime import datetime

from sqlalchemy import CheckConstraint, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from brstudio.db.models.base import Base, IdMixin, TimestampMixin, str_enum
from brstudio.db.models.enums import ProviderName


class Licence(IdMixin, TimestampMixin, Base):
    """One version of one provider's terms. Assets point at the row in force when they were made."""

    __tablename__ = "licences"
    __table_args__ = (
        UniqueConstraint("provider", "terms_url", "terms_version", name="uq_licences_terms"),
        CheckConstraint("terms_url ~ '^https://'", name="terms_url_https"),
        CheckConstraint("btrim(terms_version) <> ''", name="terms_version_not_blank"),
    )

    provider: Mapped[ProviderName] = mapped_column(str_enum(ProviderName, "provider_name"))
    terms_url: Mapped[str] = mapped_column(Text)
    terms_version: Mapped[str] = mapped_column(String(128))
    commercial_ok: Mapped[bool]
    captured_at: Mapped[datetime] = mapped_column(server_default=func.now())
