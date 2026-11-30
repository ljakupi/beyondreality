"""Create ideas and productions.

Revision ID: c1b5fa3a11c5
Revises:
Create Date: 2026-11-29 23:49:03.712448+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c1b5fa3a11c5"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Every constraint name is written out (op.f), so this migration never depends on NAMING_CONVENTION.
def upgrade() -> None:
    op.create_table(
        "ideas",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "pillar",
            sa.Enum(
                "science",
                "future",
                "history",
                name="pillar",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("score", sa.Double(), nullable=True),
        sa.Column(
            "signals",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "backlog",
                "in_production",
                "done",
                "rejected",
                name="idea_status",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            server_default="backlog",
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
            "pillar IN ('science', 'future', 'history')", name=op.f("ck_ideas_pillar")
        ),
        sa.CheckConstraint(
            "status IN ('backlog', 'in_production', 'done', 'rejected')",
            name=op.f("ck_ideas_idea_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ideas")),
    )
    op.create_table(
        "productions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("idea_id", sa.BigInteger(), nullable=True),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "format",
            sa.Enum(
                "documentary",
                "short",
                name="production_format",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            server_default="documentary",
            nullable=False,
        ),
        sa.Column("target_minutes", sa.Double(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "created",
                "running",
                "paused",
                "awaiting_review",
                "approved",
                "published",
                "failed",
                name="production_state",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            server_default="created",
            nullable=False,
        ),
        sa.Column(
            "budget_usd",
            sa.Numeric(precision=12, scale=4),
            server_default=sa.text("20"),
            nullable=False,
        ),
        sa.Column(
            "spent_usd",
            sa.Numeric(precision=12, scale=4),
            server_default=sa.text("0"),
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
        sa.CheckConstraint("budget_usd >= 0", name=op.f("ck_productions_budget_usd_non_negative")),
        sa.CheckConstraint("spent_usd >= 0", name=op.f("ck_productions_spent_usd_non_negative")),
        sa.CheckConstraint(
            "target_minutes > 0", name=op.f("ck_productions_target_minutes_positive")
        ),
        sa.CheckConstraint(
            "format IN ('documentary', 'short')", name=op.f("ck_productions_production_format")
        ),
        sa.CheckConstraint(
            "state IN ('created', 'running', 'paused', 'awaiting_review', 'approved', "
            "'published', 'failed')",
            name=op.f("ck_productions_production_state"),
        ),
        sa.ForeignKeyConstraint(
            ["idea_id"],
            ["ideas.id"],
            name=op.f("fk_productions_idea_id_ideas"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_productions")),
        sa.UniqueConstraint("slug", name=op.f("uq_productions_slug")),
    )
    op.create_index(op.f("ix_productions_idea_id"), "productions", ["idea_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_productions_idea_id"), table_name="productions")
    op.drop_table("productions")
    op.drop_table("ideas")
