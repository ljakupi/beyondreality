"""The declarative base and the conventions every table shares (ADR 0004)."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, DateTime, Enum, Identity, MetaData, Numeric, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# JSON documents are untyped by nature; callers validate them with contracts.
type JsonObject = dict[str, Any]

# Stable constraint names, so migrations can refer to (and drop) constraints by name.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


# CHECK expressions shared by tables that point at files (path and SHA-256 together).
SHA256_HEX_CHECK = "sha256 ~ '^[0-9a-f]{64}$'"
# The same segment rule as `contracts.base.RelativePath` and `library.safe_relative_path`:
# relative, no empty, hidden or `..` segments, so a stored path never leaves its folder.
RELATIVE_PATH_CHECK = "path ~ '^([A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*$'"


class Base(DeclarativeBase):
    """Base for every model: naming convention, money as Numeric(12, 4), timestamptz, JSONB."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012  (SQLAlchemy reads this class attribute)
        JsonObject: JSONB,
        Decimal: Numeric(12, 4),
        datetime: DateTime(timezone=True),
    }


class IdMixin:
    """A `bigint GENERATED ALWAYS AS IDENTITY` primary key (ADR 0004)."""

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True, sort_order=-10
    )


class TimestampMixin:
    """Timestamptz `created_at` and `updated_at`. The ORM, not the database, bumps `updated_at`."""

    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=10)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), sort_order=10
    )


def str_enum(enum: type[StrEnum], name: str) -> Enum:
    """A StrEnum stored as VARCHAR with a CHECK constraint on its values (ADR 0004)."""
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )
