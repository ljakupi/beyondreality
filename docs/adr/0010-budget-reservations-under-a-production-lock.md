# 0010. Reserve each call's estimate in the ledger, under a lock on the production

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #14

## Context

Red line 5 says no paid call starts if it would take a production over its budget. `BudgetGuard.check()` (#6) reads
the production's spend, which is the sum of its `provider_calls` rows ([ADR 0007](0007-ledger-is-the-only-record-of-spending.md)),
and compares it with the call's estimate. Stages fan calls out at once (visuals in a `TaskGroup`). Two calls can both
read the same total and both pass the check before either is recorded, so together they overspend. A video job can
also run for minutes, and its cost has to count toward the budget for that whole time, not only once it finishes.

ADR 0007 dropped `productions.spent_usd`, so there's no counter row to update atomically.

## Options considered

1. **Lock the `productions` row and reserve the estimate as a `submitted` ledger row.** `reserve()` takes
   `SELECT … FOR UPDATE` on the production, runs the budget check (which sums the ledger, including `submitted` rows),
   inserts a `submitted` row whose `cost_usd` is the estimate, then commits. `finish()` later replaces the estimate
   with the final cost.
   - Pros: check-then-reserve is atomic for each production. The reservation stays counted after the lock is
     released, for as long as the call runs. The ledger stays the only record of spending, and an async job's row is
     the same row that later holds its job id and final cost.
   - Cons: a commit before every paid call, and calls for one production reserve one at a time. A crashed sync call
     leaves a `submitted` row that keeps its estimate counted until someone cleans it up.
2. **Lock only, with no reservation row.** The lock would have to be held for the whole HTTP call (seconds to
   minutes), which serialises every call for a production and holds a transaction open across network I/O.
3. **Reservation row only, then re-check.** Insert first, re-sum, and roll back if over budget. There's no lock, but
   two calls can each see the other's reservation and both back off, so it needs a retry loop. It's harder to reason
   about and to test.
4. **`SERIALIZABLE` isolation on the check.** Postgres would abort one of two conflicting transactions, but the app
   would need serialization-failure retries everywhere the ledger is written.

## Decision

The user chose option 1. `PostgresCallLedger.reserve()` (`brstudio/providers/call_ledger.py`) does lock, check,
insert and commit in one short transaction. `db/productions.py:lock_production()` takes the lock. Calls with no
production (trend scouting, smoke tests) are recorded without a check.

A failed call's row ends as `failed`. It costs what the provider reported if it reported a cost. Otherwise it costs
$0 if the provider refused the request (an HTTP error status), and the estimate when there was no answer, because the
provider may have done the work. Once a job has been accepted, only the job's own failure closes its row. Any other
error while polling (the deadline, a failing status endpoint, no answer) leaves it `submitted` with its job id, so a
rerun resumes it and its estimate stays counted.

## Consequences

- Good:
  - Concurrent calls can't overspend. `tests/providers/test_call_ledger.py` holds the lock while two reservations
    queue up, and only one passes.
  - In-flight spend counts toward the 90% pause.
  - Async jobs survive a killed process.
- Bad / accepted costs:
  - One extra commit per paid call.
  - Reservations for one production are serialised, but only for the few milliseconds of the check.
  - Orphaned `submitted` rows over-count spend until `br resume` (M5) reconciles them. They come from a sync call
    killed mid-flight, or a job whose id was never saved. A cancelled task counts as killed: when one call in a
    `TaskGroup` fails, each cancelled sibling leaves its reservation in place. Over-counting only pauses a
    production early. It never overspends.
- Revisit when: reservations show up as lock waits in profiles. Then shard the check per stage, or keep a reserved
  total maintained by a trigger.
