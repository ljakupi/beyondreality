# 0017. Doctor auth checks skip the call pipeline; live smoke runs record in the dev ledger

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #21

## Context

#21 makes `br doctor` prove each API key works and adds `make smoke-live`, which runs every live test under one
$2 cap. Two rules pull against each other here:

- Red line 3 sends every provider call through `brstudio/providers/` and its `CallPipeline` (cache, ledger,
  budget). An auth check is a request to a vendor, but it generates nothing and costs nothing. It has no
  production, and its answer must be fresh.
- ADR 0007 makes `provider_calls` the only record of spending. Until now, each live test held its spend in an
  in-memory ledger capped at $0.50. Nothing capped the run as a whole: five tests could spend $2.50 under
  `--budget-usd 2`, and none of it reached the ledger.

ElevenLabs keys are scoped per endpoint, and a key can't list its own permissions. The #18 live run failed on a
key without Forced Alignment.

## Options considered

1. **Auth checks through `CallPipeline`.** Pros: one path for every request. Cons: a $0 reservation and a
   ledger row on every `br doctor` run, with no production to attach them to. A cached "key works" answer would
   defeat the check.
2. **Auth checks in `brstudio/providers/`, outside the pipeline.** They still use `RetryingSender`, with a 3 s
   timeout and one retry. Pros: free and fresh, with nothing recorded. Cons: a second, narrow way to reach a
   vendor, kept honest only by the fact that nothing in it can generate.
3. **ElevenLabs: key validity only (`GET /user`).** Pros: certain to be free. Cons: a missing permission still
   shows up only on the first paid call.
4. **ElevenLabs: probe each permission with a request built to fail validation.** That means an unknown voice,
   a non-audio file, or a length below the minimum. Pros: names the missing permission before any spend.
   Cons: only the text-to-speech probe is known to hit the permission check before validation. For the others
   it's inferred.
5. **Smoke runs on a session-wide in-memory ledger.** Pros: needs no database. Cons: the spend never reaches
   `provider_calls` or `br cost`, which contradicts ADR 0007.
6. **Smoke runs in the dev database ledger, under a `smoke-live-<UTC time>` production whose budget is
   `--budget-usd`.** Pros: the budget guard caps the whole run in code, and `br cost <slug>` shows the run.
   Cons: live runs need Postgres, and the dev database collects one small production per run.

## Decision

The user chose options 2, 4 and 6:

- **Auth checks:** they're free, and caching or recording them would add nothing.
- **ElevenLabs probes:** naming a missing permission up front is worth an inferred, documented assumption.
- **Smoke runs:** real spending belongs in the real ledger. A whole-run cap enforced in code is the point of
  the $2 limit.

Each live test still asserts that its own share stays under $0.50.

## Consequences

- Good:
  - `br doctor` says which key is refused, which model a key can't use, and which ElevenLabs permission is
    missing, all at no cost.
  - A smoke run can't exceed its budget. It pauses at 90%, like any production.
- Bad / accepted costs:
  - If ElevenLabs validated a body before checking permissions, a key without Music or Sound Effects would pass
    the doctor and fail on its first real call.
  - Live runs fail without Postgres.
  - Smoke productions accumulate in the dev database. They're cheap, labelled rows that keep the spending
    history.
- Revisit when:
  - an auth check needs a paid request, which must then go through the pipeline
  - ElevenLabs offers a way for a key to read its own permissions
  - a run shows a probe answering 2xx, which means something was generated
