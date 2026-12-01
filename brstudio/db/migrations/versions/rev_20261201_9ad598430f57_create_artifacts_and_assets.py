"""Create artifacts and assets, and give productions their library folder number.

Revision ID: 9ad598430f57
Revises: 5c780c71aa21
Create Date: 2026-12-01 08:52:31.710071+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9ad598430f57"
down_revision: str | Sequence[str] | None = "5c780c71aa21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Relative, with no empty, hidden or `..` segments (db/models/base.py: RELATIVE_PATH_CHECK).
RELATIVE_PATH = "path ~ '^([A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*$'"
SHA256_HEX = "sha256 ~ '^[0-9a-f]{64}$'"


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)
        for name in ("created_at", "updated_at")
    ]


# Every constraint name is written out (op.f), so this migration never depends on NAMING_CONVENTION.
def upgrade() -> None:
    op.add_column("productions", sa.Column("folder_number", sa.Integer(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_productions_folder_number"), "productions", ["folder_number"]
    )
    op.create_check_constraint(
        op.f("ck_productions_folder_number_positive"), "productions", "folder_number > 0"
    )
    _create_artifacts()
    _create_assets()


def _create_artifacts() -> None:
    op.create_table(
        "artifacts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("production_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(RELATIVE_PATH, name=op.f("ck_artifacts_path_relative")),
        sa.CheckConstraint(SHA256_HEX, name=op.f("ck_artifacts_sha256_hex")),
        sa.CheckConstraint("version > 0", name=op.f("ck_artifacts_version_positive")),
        sa.ForeignKeyConstraint(
            ["production_id"],
            ["productions.id"],
            name=op.f("fk_artifacts_production_id_productions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artifacts")),
        sa.UniqueConstraint("production_id", "kind", "version", name=op.f("uq_artifacts_version")),
    )
    op.create_index(op.f("ix_artifacts_production_id"), "artifacts", ["production_id"])


def _create_assets() -> None:
    op.create_table(
        "assets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("production_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "image",
                "video",
                "audio",
                name="media_kind",
                native_enum=False,
                create_constraint=False,
                length=32,
            ),
            nullable=False,
        ),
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
            nullable=True,
        ),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=True),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("duration_s", sa.Double(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("fps", sa.Double(), nullable=True),
        sa.Column("qc_score", sa.Double(), nullable=True),
        sa.Column("licence_id", sa.BigInteger(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "kind IN ('image', 'video', 'audio')", name=op.f("ck_assets_media_kind")
        ),
        sa.CheckConstraint(
            "provider IN ('openai', 'anthropic', 'elevenlabs', 'higgsfield')",
            name=op.f("ck_assets_provider_name"),
        ),
        sa.CheckConstraint(RELATIVE_PATH, name=op.f("ck_assets_path_relative")),
        sa.CheckConstraint(SHA256_HEX, name=op.f("ck_assets_sha256_hex")),
        sa.CheckConstraint(
            "(provider IS NULL) = (model IS NULL)", name=op.f("ck_assets_provider_with_model")
        ),
        sa.CheckConstraint(
            "(width IS NULL) = (height IS NULL)", name=op.f("ck_assets_resolution_complete")
        ),
        sa.CheckConstraint("duration_s > 0", name=op.f("ck_assets_duration_s_positive")),
        sa.CheckConstraint("fps > 0", name=op.f("ck_assets_fps_positive")),
        sa.CheckConstraint("width > 0 AND height > 0", name=op.f("ck_assets_resolution_positive")),
        sa.ForeignKeyConstraint(
            ["licence_id"],
            ["licences.id"],
            name=op.f("fk_assets_licence_id_licences"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["production_id"],
            ["productions.id"],
            name=op.f("fk_assets_production_id_productions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assets")),
        sa.UniqueConstraint("production_id", "path", name=op.f("uq_assets_path")),
    )
    op.create_index(op.f("ix_assets_licence_id"), "assets", ["licence_id"])
    op.create_index(op.f("ix_assets_production_id"), "assets", ["production_id"])


def downgrade() -> None:
    op.drop_table("assets")  # drops its indexes and constraints with it
    op.drop_table("artifacts")
    op.drop_constraint(op.f("ck_productions_folder_number_positive"), "productions", type_="check")
    op.drop_constraint(op.f("uq_productions_folder_number"), "productions", type_="unique")
    op.drop_column("productions", "folder_number")
