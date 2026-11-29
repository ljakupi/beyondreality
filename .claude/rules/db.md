---
paths:
  - "brstudio/db/**"
  - "alembic/**"
  - "migrations/**"
---
# Database and migrations

Use `/db-migration` for schema changes.

- SQLAlchemy 2.0 style only: `DeclarativeBase`, `Mapped[...]`, `mapped_column`, `select()`. No legacy `Query` API.
- Every table has an `id` (M0 picks UUID or bigint identity project-wide; then keep it), plus `created_at` and `updated_at` (timestamptz, server defaults).
- Money columns are `Numeric(12, 4)`. JSON columns are `JSONB`. Enumerations are Postgres enums or check constraints mirrored by a `StrEnum`.
- Rows that point at files store `path` and `sha256` together.
- Foreign keys always have an index and an explicit `ondelete`.
- Never edit a migration that has been merged to `main`. Add a new one.
