"""Backfill productions.look: every production made so far was made in the realism look.

Before #139 the channel had one look, now named `cinematic-realism` in the brand bible, so each
production with a library folder (a `br run` or `br new` one) gets it, and a rerun finishes it in
that look. Rows without a folder (live smoke runs) keep null. Idempotent: only null rows change.
Downgrade empties the column again; the previous revision drops it.

Revision ID: 89b788e09a56
Revises: f4428378d395
Create Date: 2026-12-04 16:52:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "89b788e09a56"
down_revision: str | Sequence[str] | None = "f4428378d395"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REALISM = "cinematic-realism"
productions = sa.table(
    "productions",
    sa.column("look", sa.String),
    sa.column("folder_number", sa.Integer),
)


def upgrade() -> None:
    op.execute(
        productions.update()
        .where(productions.c.look.is_(None), productions.c.folder_number.is_not(None))
        .values(look=REALISM)
    )


def downgrade() -> None:
    op.execute(productions.update().where(productions.c.look == REALISM).values(look=None))
