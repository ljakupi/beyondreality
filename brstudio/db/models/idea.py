"""`ideas`: the ranked content backlog."""

from sqlalchemy import Double, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from brstudio.db.models.base import Base, IdMixin, JsonObject, TimestampMixin, str_enum
from brstudio.db.models.enums import IdeaStatus, Pillar


class Idea(IdMixin, TimestampMixin, Base):
    """A candidate topic, scored by trend intelligence."""

    __tablename__ = "ideas"

    title: Mapped[str] = mapped_column(Text)
    pillar: Mapped[Pillar] = mapped_column(str_enum(Pillar, "pillar"))
    score: Mapped[float | None] = mapped_column(Double)
    signals: Mapped[JsonObject] = mapped_column(server_default=text("'{}'::jsonb"))
    status: Mapped[IdeaStatus] = mapped_column(
        str_enum(IdeaStatus, "idea_status"), server_default=IdeaStatus.BACKLOG.value
    )
