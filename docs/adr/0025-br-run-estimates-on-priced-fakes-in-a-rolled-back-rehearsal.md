# 0025. `br run` estimates on priced fakes, in a rehearsal that keeps nothing

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #30

## Context

M3 ends with the first live runs (#30). Before any spending, `br run` must show the calls it plans and their
estimated cost (`--dry-run`), and a live run must show that estimate and ask before it spends. The calls a run
makes depend on what earlier stages return: how many narration tracks, shots and clips, and how long each one is.
So the plan can't be read off the script alone. The estimate also has to work offline and without keys.

Two existing behaviours make the obvious approach dangerous. `br run` reuses a production by slug and skips every
stage whose artifact is saved ([ADR 0019](0019-br-run-reuses-the-production-and-skips-saved-stages.md)). A dry run
that saved fake artifacts under the real slug would therefore have the next live run reuse them. On the other
hand, a dry run of a production that is half done, or done, should reuse what is saved and price only the rest:
a rerun of a finished topic costs $0.

## Options considered

1. **Estimate from the topic alone** (a formula per stage from `--minutes`). Pros: instant, and no database.
   Cons: it duplicates each stage's fan-out logic, drifts from the real requests, and can't see saved stages or
   the cache.
2. **Run the pipeline on the fakes, priced by the real adapters, and keep nothing.** Each fake is wrapped so every
   request is first priced by the real adapter's `estimate_cost`, the same code the adapter runs before it calls.
   The rows go into one transaction that is rolled back, and the files into a throwaway library root. Pros: the
   stages, fan-outs, retries and reuse are the real ones. A request the real adapter would refuse surfaces before
   any money is spent. Cons: it takes as long as an offline run (a few seconds, including a fake render), and the
   counts follow the fakes' outputs.
3. **Same as 2, but in a separate dry-run production** (a suffixed slug). Cons: it leaves rows and folders behind,
   and it can't reuse the real production's saved stages.

## Decision

Option 2.

- Each real adapter exposes a pure `estimate_cost(config, request)`. It returns the `CallSpec` it would send:
  request body, inputs and estimate, with no key and no HTTP. The adapter uses it too, and a test per adapter pins
  it to the call the adapter reserves.
- `providers/priced.py` wraps a `Providers` bundle. Each request is priced by `Estimators` (built from
  `models.yaml` alone) into a `CallPlan`, then answered by the wrapped fake. A request whose answer the real
  response cache holds is planned at $0. A request the real adapter refuses is recorded as a problem rather than
  priced, so one dry run lists every problem (for example a placeholder voice). Refusals are `UnusableInputError`,
  `UnusableModelError`, `UnsupportedSchemaError` and `UnknownModelError`.
- `orchestrator/dry_run.py` runs `run_production` inside a single transaction on one connection, with savepoint
  sessions, and rolls it back. Its library root is `library/.scratch/dry-run-*/`, which is removed afterwards. If
  the production exists, its folder is first hard-linked into that root, so saved stages are reused as they would
  be live. Library files are never changed in place, so the links are safe.
- The rehearsal logs inside `logging.rehearsal()`: every line carries `dry_run=true`, and lines below ERROR
  show only with `-v`, so its stages don't read as real work.
- `br run --dry-run` prints the stages to run, one line per provider and model, and the total. It exits 1 with the
  problems on stderr if a live run would stop. A live run prints the same estimate first and stops before spending
  if there are problems. Otherwise it asks before spending, unless `--yes` is given or the estimate is $0.00. Its
  cost report shows the estimate next to what the run actually spent. `--offline` runs spend nothing, so they skip
  the estimate.

## Consequences

- Good: the estimate comes from the same stage code and the same pricing code a live run uses. A finished
  production's estimate is $0, so its rerun goes ahead without asking. A placeholder voice or an over-long prompt
  stops a live run before its first paid call instead of partway through.
- Bad / accepted costs:
  - The counts and lengths after the first stage that runs come from the fakes' sample outputs (the packaged
    script sample has 4 lines and 4 shots), not from what the real model will write. For a longer film the
    estimate undercounts until the fakes scale with `--minutes`.
  - The estimate includes the retries the fakes needed (a narration take is retimed once), but not the retries a
    real gate may ask for.
  - A cache hit is detected only for requests whose inputs are already real, in practice those of the first stage
    that runs.
  - A dry run holds one connection and one open transaction for a few seconds.
- Revisit when: the fakes size their outputs from `--minutes` (then the estimate scales), M5's `stage_runs`
  replaces reuse by saved artifact ([ADR 0019](0019-br-run-reuses-the-production-and-skips-saved-stages.md)), or
  the estimate's error against actual spend in the ledger is consistently large.
