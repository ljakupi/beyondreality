# 0007. The cost ledger is the only record of spending

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #6

## Context

#5 created `productions.spent_usd`, following the plan's data model. #6 adds `provider_calls`, the cost ledger,
which records every paid call with its cost. The budget guard needs a production's spend before every paid call
(red line 5), and `br cost` prints it. A production makes a few hundred calls at most.

If both exist, we have two records of the same number, and they must never disagree. A budget check that reads a
stale total would let the production overspend.

## Options considered

1. **Drop `spent_usd`; spend is `SUM(provider_calls.cost_usd)`.**
   - Pros: one source of truth that can't drift.
   - Cons: every check runs an aggregate query. It's indexed on `production_id` and cheap at this scale.
2. **Keep `spent_usd` and update it in the same transaction as each ledger row.**
   - Pros: a cheap read for dashboards, and a row to lock.
   - Cons: two writes per call. The column drifts whenever a row is written, corrected or deleted outside
     `CostLedger.record()`, and the guard would have to choose which number to trust.
3. **Leave `spent_usd` unused.**
   - Pros: no schema change.
   - Cons: a column that always reads 0 misleads anyone who queries it.

## Decision

The user chose option 1. The migration drops `productions.spent_usd`, and `CostLedger.spent()` sums the ledger. Its
`downgrade()` restores the column and fills it from the ledger, so nothing is lost by rolling back.

## Consequences

- Good: the guard, `br cost` and any report read the same number. Correcting a call's cost corrects the spend.
- Bad / accepted costs:
  - Every budget check runs a `SUM`.
  - A future concurrency fix (reserving an estimate while a call runs, #14) can't lock a counter row. It has to lock
    the `productions` row, or record a reservation in the ledger.
- Revisit when: per-production call counts reach the tens of thousands and the `SUM` shows up in profiles. Then add
  a cached total that is maintained by a trigger, not by application code.
