---
name: db-migration
description: Change the PostgreSQL schema safely — SQLAlchemy model, Alembic migration reviewed by hand, reversible downgrade and a migration test. Use whenever a table, column, index, constraint or enum changes.
argument-hint: "[change description]"
---

# Database change: $ARGUMENTS

Current migration head:

!`uv run alembic current 2>&1 | tail -3 || true`

Follow `.claude/rules/db.md`.

1. Change the SQLAlchemy models in `brstudio/db/models/` first.
2. Generate the migration: `uv run alembic revision --autogenerate -m "<imperative summary>"`.
3. **Read the generated file and fix it by hand.** Autogenerate misses or mangles: enum type changes, server
   defaults, column renames (it emits drop plus add, which loses data), check constraints, and JSONB defaults.
4. Write a real `downgrade()` that reverses `upgrade()`. If an operation truly can't be reversed, raise in
   `downgrade()` with an explanation, and say so in the PR.
5. Adding a `NOT NULL` column to a table with rows: add it nullable, backfill, then add the constraint, in
   separate steps or separate migrations.
6. Data migrations go in their own revision, are idempotent, and don't import app models (use `sa.table()`).
7. Test on the test database: `upgrade head` → `downgrade -1` → `upgrade head`, plus a test that the model
   metadata matches the migrated schema (no pending autogenerate diff).
8. Never edit a migration that is already on `main`.
