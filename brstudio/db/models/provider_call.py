"""`provider_calls`: the cost ledger. One row per paid provider call (red line 5)."""

from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from brstudio.db.models.base import Base, IdMixin, TimestampMixin, str_enum
from brstudio.db.models.enums import CostSource, ProviderCallStatus, ProviderName


class ProviderCall(IdMixin, TimestampMixin, Base):
    """A provider call and what it cost. A production's spending is the sum of its rows."""

    __tablename__ = "provider_calls"
    __table_args__ = (
        CheckConstraint("cost_usd >= 0", name="cost_usd_non_negative"),
        CheckConstraint("latency_ms >= 0", name="latency_ms_non_negative"),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_sha256_hex"),
    )

    # Nullable: some calls (trend scouting, live smoke tests) belong to no production.
    # SET NULL keeps the money record when a production is deleted.
    production_id: Mapped[int | None] = mapped_column(
        ForeignKey("productions.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[ProviderName] = mapped_column(str_enum(ProviderName, "provider_name"))
    model: Mapped[str] = mapped_column(String(128))
    # Not unique: a retried or re-run request repeats its hash.
    request_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[ProviderCallStatus] = mapped_column(
        str_enum(ProviderCallStatus, "provider_call_status")
    )
    cost_usd: Mapped[Decimal] = mapped_column(server_default=text("0"))
    cost_source: Mapped[CostSource] = mapped_column(str_enum(CostSource, "cost_source"))
    latency_ms: Mapped[int | None]  # null while an async job is still submitted
    error: Mapped[str | None] = mapped_column(Text)
    external_job_id: Mapped[str | None] = mapped_column(String(255))
