---
paths:
  - "brstudio/db/**"
  - "alembic/**"
  - "migrations/**"
---
# Database and migrations

Use `/db-migration` for schema changes.

- SQLAlchemy 2.0 style only: `DeclarativeBase`, `Mapped[...]`, `mapped_column`, `select()`. No legacy `Query` API.
- Every model inherits `IdMixin` and `TimestampMixin` from `brstudio/db/models/base.py`. That gives it an `id bigint GENERATED ALWAYS AS IDENTITY` plus `created_at` and `updated_at` (timestamptz, server defaults). See ADR 0004.
- Money columns are `Numeric(12, 4)` (annotate `Decimal`). JSON columns are `JSONB` (annotate `JsonObject`). Enumerations are a `StrEnum` stored through `str_enum()`, as `VARCHAR(32)` plus a named CHECK constraint, never a native Postgres enum. Adding a value means a migration that recreates that constraint by hand, because autogenerate won't notice.
- Constraint names come from `NAMING_CONVENTION` (`ck_<table>_<name>`, `uq_<table>_<column>`, `fk_…`, `ix_…`). Give every `CheckConstraint` a short `name=`.
- A migration writes every constraint name out with `op.f(...)`, so it never depends on `NAMING_CONVENTION` at run time. Autogenerate does that for most constraints but not for enum CHECKs: change its `sa.Enum(..., create_constraint=True)` to `False` and add an explicit `sa.CheckConstraint("<col> IN (...)", name=op.f("ck_<table>_<enum name>"))`. `tests/db/test_migrations.py` asserts the names.
- Import every new model in `brstudio/db/models/__init__.py`, or Alembic and the no-diff test won't see it.
- Rows that point at files store `path` and `sha256` together.
- Foreign keys always have an index and an explicit `ondelete`.
- Never edit a migration that has been merged to `main`. Add a new one.
