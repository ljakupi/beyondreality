"""Add productions.look, the brand-bible look a production is made in (#139, ADR 0032).

Revision ID: f4428378d395
Revises: 9ad598430f57
Create Date: 2026-12-04 16:50:27.216439+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4428378d395"
down_revision: str | Sequence[str] | None = "9ad598430f57"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A brand-bible look name: lowercase words joined by single hyphens (db/models/production.py).
LOOK_NAME = "look ~ '^[a-z0-9]+(-[a-z0-9]+)*$'"


def upgrade() -> None:
    op.add_column("productions", sa.Column("look", sa.String(length=64), nullable=True))
    op.create_check_constraint(op.f("ck_productions_look_name"), "productions", LOOK_NAME)


def downgrade() -> None:
    op.drop_constraint(op.f("ck_productions_look_name"), "productions", type_="check")
    op.drop_column("productions", "look")
