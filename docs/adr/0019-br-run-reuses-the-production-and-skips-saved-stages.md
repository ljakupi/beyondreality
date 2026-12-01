# 0019. `br run` reuses a production by slug and skips stages whose artifact is saved

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #23

## Context

`br run "<topic>" --minutes N` (#23) is the walking skeleton every M3 stage plugs into. Its acceptance
criteria require that running the same topic twice makes **zero** new provider requests the second time,
checked on the fake providers' request recorders.

The response cache can't give that on its own. Fakes never read or write it, so a later live run is never
served a fake answer ([ADR 0011](0011-fake-providers-ship-in-the-package.md)). Live calls would hit the cache,
but a stage still asks its provider, and `stage_runs` (the record a resumable state machine would read) only
arrives in M5 (#35, #36). `br new` also refuses a slug that already exists, so a naive second `br run` couldn't
even start.

## Options considered

1. **A new production on every run** (suffix the slug). Pros: no reuse rules to get wrong. Cons: every run
   calls every provider again, and the zero-requests check would need a cache in front of the fakes, which
   goes against ADR 0011. It also leaves a trail of half-finished productions.
2. **Reuse the production by slug and skip any stage whose artifact is already saved.** Pros: idempotent at
   the stage level, for fakes and real providers alike. A saved artifact is loaded with its hash checked
   (`ArtifactStore.load_latest`) and handed to later stages, so a rerun after a failure picks up where the
   last one stopped. Cons: "saved" is the only signal, so changing a prompt or an upstream artifact doesn't
   rerun a stage on its own.
3. **Build `stage_runs` and resume now.** Pros: the final design. Cons: it's M5's scope (#35-#37), with its own
   table, state machine and retry budgets. It would turn the skeleton into the orchestrator milestone.

## Decision

Option 2. `br run` calls `find_or_create_production`. For an existing slug, it refuses a different topic
(title), `--minutes` or `--pillar` rather than reusing a production made for another request. The runner
skips each stage whose kind already has a saved artifact, and passes that artifact on as the stage's output.
An L0 stage is never skipped this way: it needs a human approval first, so it's refused until M9. A saved
file whose hash no longer matches raises `LibraryIntegrityError` instead of being silently regenerated.

## Consequences

- Good: the second run of a topic costs nothing and makes no provider requests. A run that stops at a failed
  gate keeps the stages before it.
- Good: each stage stays a pure `inputs → run → gate` function; skipping lives in the runner only.
- Bad / accepted costs: to regenerate a stage you start a new production (`--slug`) until M5 or the review
  app's targeted reruns (M9) can invalidate one stage. A production keeps the length and topic it was
  created with.
- Revisit when: M5 adds `stage_runs` (#35, #36). Resume should then come from the stage run records, and
  skipping by saved artifact either becomes their "completed" state or goes away.
