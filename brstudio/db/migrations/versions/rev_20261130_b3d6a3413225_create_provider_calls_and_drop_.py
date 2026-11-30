"""Create provider_calls and drop productions.spent_usd.

The ledger becomes the only record of spending: a production's spend is the sum of its calls.

Revision ID: b3d6a3413225
Revises: c1b5fa3a11c5
Create Date: 2026-11-30 11:25:11.076238+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3d6a3413225"
down_revision: str | Sequence[str] | None = "c1b5fa3a11c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Every constraint name is written out (op.f), so this migration never depends on NAMING_CONVENTION.
def upgrade() -> None:
    op.create_table(
        "provider_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("production_id", sa.BigInteger(), nullable=True),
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
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "submitted",
                "succeeded",
                "failed",
                name="provider_call_status",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "cost_usd",
            sa.Numeric(precision=12, scale=4),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "cost_source",
            sa.Enum(
                "estimate",
                "reported",
                name="cost_source",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("external_job_id", sa.String(length=255), nullable=True),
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
            "request_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_provider_calls_request_hash_sha256_hex"),
        ),
        sa.CheckConstraint("cost_usd >= 0", name=op.f("ck_provider_calls_cost_usd_non_negative")),
        sa.CheckConstraint(
            "latency_ms >= 0", name=op.f("ck_provider_calls_latency_ms_non_negative")
        ),
        sa.CheckConstraint(
            "provider IN ('openai', 'anthropic', 'elevenlabs', 'higgsfield')",
            name=op.f("ck_provider_calls_provider_name"),
        ),
        sa.CheckConstraint(
            "status IN ('submitted', 'succeeded', 'failed')",
            name=op.f("ck_provider_calls_provider_call_status"),
        ),
        sa.CheckConstraint(
            "cost_source IN ('estimate', 'reported')",
            name=op.f("ck_provider_calls_cost_source"),
        ),
        sa.ForeignKeyConstraint(
            ["production_id"],
            ["productions.id"],
            name=op.f("fk_provider_calls_production_id_productions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_calls")),
    )
    op.create_index(
        op.f("ix_provider_calls_production_id"), "provider_calls", ["production_id"], unique=False
    )
    op.create_index(
        op.f("ix_provider_calls_request_hash"), "provider_calls", ["request_hash"], unique=False
    )
    op.drop_column("productions", "spent_usd")


def downgrade() -> None:
    op.add_column(
        "productions",
        sa.Column(
            "spent_usd",
            sa.Numeric(precision=12, scale=4),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_productions_spent_usd_non_negative"), "productions", "spent_usd >= 0"
    )
    # Carry the ledger's totals back, so downgrading keeps each production's spending.
    op.execute(
        "UPDATE productions SET spent_usd = calls.total "
        "FROM (SELECT production_id, SUM(cost_usd) AS total FROM provider_calls "
        "WHERE production_id IS NOT NULL GROUP BY production_id) AS calls "
        "WHERE productions.id = calls.production_id"
    )
    op.drop_index(op.f("ix_provider_calls_request_hash"), table_name="provider_calls")
    op.drop_index(op.f("ix_provider_calls_production_id"), table_name="provider_calls")
    op.drop_table("provider_calls")
