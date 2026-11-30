---
paths:
  - "brstudio/contracts/**"
  - "schemas/**"
  - "tests/fixtures/contracts/**"
  - "brstudio/contracts/samples/**"
---
# Contracts (Pydantic artifacts and JSON Schemas)

- Contracts are the API between stages, the database, LLM structured outputs and editors. They import nothing from the rest of `brstudio`.
- Every artifact model extends `Artifact` (`contracts/base.py`: frozen, `extra="forbid"`, strict; ADR 0008), sets a `kind`, declares `schema_version: Literal["<major>.<minor>"]` with no default, is added to `contracts/registry.py`, and has field descriptions (they end up in the LLM's JSON Schema, so write them for the model).
- Containers are immutable: tuples for arrays, and `FrozenMapping[K, V]` for mappings. Nested parts extend `ContractModel`; reuse `SnakeName` and `NonBlank` from `contracts/base.py`. Strict mode means Python callers pass tuples; files and LLM output go through `model_validate_json`.
- Use constrained types (`PositiveFloat`, `Annotated[..., Field(ge=, le=)]`, `StrEnum`) instead of validating later.
- Cross-field rules (no timeline overlaps, durations that add up) go in `model_validator(mode="after")` with clear error messages.
- **Changing a contract:** additive and optional → minor bump. Removing, renaming or tightening → major bump plus an ADR. Then run `make schemas` to re-export `schemas/*.json` (never hand-edit them) and update the sample in `brstudio/contracts/samples/` and the invalid fixtures in `tests/fixtures/contracts/`.
- Every contract has at least one valid and one invalid fixture, with a test asserting each.
- `edit_plan` is produced only by deterministic code from storyboard, alignment and selected assets. No LLM ever writes it.
