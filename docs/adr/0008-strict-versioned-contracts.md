# 0008. Contracts are strict, immutable and state their version

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #8

## Context

Every stage exchanges Pydantic artifacts (`brstudio/contracts/`). They are exported to JSON Schema (`schemas/`), used
as LLM structured-output schemas, stored on disk and in Postgres, and checked by `br validate`. #8 adds the `Artifact`
base that every later contract (#9 to #12) inherits. Once those artifacts exist on disk, tightening the base is a
breaking change: `.claude/rules/contracts.md` then requires a major bump and an ADR for every contract. So the base's
defaults have to be right before the first concrete contract lands.

Pydantic's defaults are loose in three ways that matter here:
- A field with a default may be missing from the input.
- Lax mode coerces types: `"true"` → `True`, `"0.5"` → `0.5`, `0` → `False`. The exported JSON Schema rejects all of
  these, so the model (the source of truth) and the schema would disagree.
- `frozen=True` stops field reassignment, but a `dict` field can still be changed in place.

## Options considered

1. **Pydantic defaults, with `schema_version` defaulted to the current version.** Least typing for callers. But a file
   missing the field is silently read as the current version, and lax coercion lets `br validate` pass output the
   schema rejects.
2. **Strict, versioned and immutable base.** `schema_version` is a required one-value `Literal`. Validation is
   `strict=True`, and containers are tuples or read-only mappings. The model and the schema accept the same input,
   and nothing changes after validation. Callers write a little more.
3. **Strict validation only at the edges** (`model_validate_json(..., strict=True)` in `br validate` and the LLM
   parsers). This leaves Python construction lax, but every call site has to remember the flag, and a missed one is
   silent.

## Decision

We choose option 2.
- `Artifact` uses `ConfigDict(extra="forbid", frozen=True, strict=True)`.
- `schema_version: Literal["<major>.<minor>"]` has no default.
- Mappings are stored as `FrozenMap`, a read-only copy that still hashes, copies and pickles.

Each choice closes a silent failure:
- An old file can't be read as a newer version.
- An LLM output with a string where a number belongs is rejected rather than coerced.
- A gate result can't change after it's been checked.

The user approved the required version in the #8 plan, and strict mode with read-only containers after the #8 review.

## Consequences

- Good: `br validate`, the exported schema and LLM structured outputs accept the same input, and the version is
  always explicit. OpenAI's strict structured outputs need every field required anyway.
- Bad / accepted costs:
  - Code passes `schema_version="1.0"` when it builds an artifact.
  - Python construction needs tuples for array fields, because strict Python mode rejects lists. JSON input still
    accepts arrays, and whole numbers for floats.
  - Mapping fields use the `FrozenMapping[K, V]` type from `contracts/base.py` (added in #9), which stores a `FrozenMap` and serializes a plain dict.
- Revisit when: an LLM provider's structured output routinely sends values that only coercion would accept, or
  building artifacts in code becomes a burden. A builder helper would fix the latter without loosening validation.
