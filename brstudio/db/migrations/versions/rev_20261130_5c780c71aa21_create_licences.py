"""Create licences: provider terms captured when an asset is generated.

Revision ID: 5c780c71aa21
Revises: b3d6a3413225
Create Date: 2026-11-30 19:08:53.069960+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c780c71aa21"
down_revision: str | Sequence[str] | None = "b3d6a3413225"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Every constraint name is written out (op.f), so this migration never depends on NAMING_CONVENTION.
def upgrade() -> None:
    op.create_table(
        "licences",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "provider",
            sa.Enum(
                "openai",
                "anthropic",
                "elevenlabs",
                "higgsfield",
                name="provider_name",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("terms_url", sa.Text(), nullable=False),
        sa.Column("terms_version", sa.String(length=128), nullable=False),
        sa.Column("commercial_ok", sa.Boolean(), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(terms_version) <> ''", name=op.f("ck_licences_terms_version_not_blank")
        ),
        sa.CheckConstraint("terms_url ~ '^https://'", name=op.f("ck_licences_terms_url_https")),
        sa.CheckConstraint(
            "provider IN ('openai', 'anthropic', 'elevenlabs', 'higgsfield')",
            name=op.f("ck_licences_provider_name"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_licences")),
        sa.UniqueConstraint(
            "provider", "terms_url", "terms_version", name=op.f("uq_licences_terms")
        ),
    )


def downgrade() -> None:
    op.drop_table("licences")
