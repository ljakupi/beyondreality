"""`productions`: one documentary or short in flight, with its budget."""

from decimal import Decimal

from sqlalchemy import CheckConstraint, Double, ForeignKey, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from brstudio.db.models.base import Base, IdMixin, TimestampMixin, str_enum
from brstudio.db.models.enums import ProductionFormat, ProductionState


class Production(IdMixin, TimestampMixin, Base):
    """A production and its budget, a hard cap (red line 5). Spend is in the ledger (ADR 0007)."""

    __tablename__ = "productions"
    __table_args__ = (
        CheckConstraint("budget_usd >= 0", name="budget_usd_non_negative"),
        CheckConstraint("target_minutes > 0", name="target_minutes_positive"),
        CheckConstraint("folder_number > 0", name="folder_number_positive"),
    )

    # Nullable: a production can start from a topic given on the command line.
    idea_id: Mapped[int | None] = mapped_column(
        ForeignKey("ideas.id", ondelete="SET NULL"), index=True
    )
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    title: Mapped[str] = mapped_column(Text)
    format: Mapped[ProductionFormat] = mapped_column(
        str_enum(ProductionFormat, "production_format"),
        server_default=ProductionFormat.DOCUMENTARY.value,
    )
    target_minutes: Mapped[float] = mapped_column(Double)
    state: Mapped[ProductionState] = mapped_column(
        str_enum(ProductionState, "production_state"),
        server_default=ProductionState.CREATED.value,
    )
    budget_usd: Mapped[Decimal] = mapped_column(server_default=text("20"))
    # NNNN of its library folder, `library/NNNN-<slug>/` (ADR 0012, ADR 0018). Null for
    # productions with no folder, such as live smoke runs.
    folder_number: Mapped[int | None] = mapped_column(unique=True)
