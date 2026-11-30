# 0014. Anthropic structured output sends mappings as entry lists; refusals aren't re-run elsewhere

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #17

## Context

The Anthropic adapter (#17) is the `Critic`. Stages ask it for verdicts in a contract's shape, above all
`GateResult`, through Anthropic's structured output (`output_config.format`). Two of Anthropic's rules force
decisions.

1. **Every object must be closed.** Anthropic accepts `additionalProperties: false` and nothing else, so a
   free-form mapping can't be expressed. `GateResult.scores` is one (criterion name → score), and other
   contracts have more. OpenAI has the same limit, and its adapter refuses such schemas (#16).
2. **Refusals.** Anthropic's safety classifiers can decline a request (`stop_reason: "refusal"`). Anthropic
   offers server-side fallbacks (`fallbacks: "default"`, a beta) that re-run a declined request on another
   model it picks, inside the same call. Anthropic's own guidance turns them on by default for Claude Opus 5.5.

## Options considered

For mappings:

1. **Refuse mappings, as the OpenAI adapter does.** Simple, but `GateResult` couldn't be a critique at all.
2. **A critic-only contract with scores as a list**, converted to `GateResult` by each stage. It adds a
   contract and leaves the same conversion work to every stage, and it doesn't help the next contract with a
   mapping.
3. **Encode mappings in the adapter.** The schema sent to Anthropic replaces each mapping with a list of
   `{key, value}` entries. `OutputSchema.decode` walks the original schema and turns those lists back into
   mappings before the answer is validated. Stages see their own contract unchanged.

For refusals:

1. **Turn fallbacks on.** A refusal may still return a verdict. But the fallback model is Anthropic's choice:
   its price isn't in `models.yaml`, so the ledger would cost the call at the wrong rate (red line 8). It's
   also a beta, and a grade from an unregistered model is harder to reason about.
2. **Leave them off.** A refusal raises `ModelOutputError`, the ledger records a failed call at its reported
   cost, and the stage retries or escalates, as for any unusable output (ADR 0013).

## Decision

- **Mappings: option 3.** It keeps every contract usable as a critique with no stage-side code. The decoder
  refuses what it couldn't read back: an open object, a union of a mapping and a list, more than one key
  pattern. A key given twice is unusable output.
- **Refusals: option 2.** Every cost stays priced from the registry, and refusals follow the existing
  unusable-output path.

## Consequences

- Good: `GateResult` and any other contract with a mapping work as critiques unchanged. The ledger never
  prices a model it doesn't know.
- Bad / accepted costs:
  - The model sees a list where the contract has a mapping. Its description says to give each key once, and
    duplicates are caught, but it is one more thing for the model to get right.
  - A refused critique costs a retry, or escalates, where a fallback might have answered.
  - The decoder picks union members by the answer's JSON shape. Two object members that both fit an answer
    are decoded as the first, which would matter only if both held mappings in different places.
- Revisit when: Anthropic supports non-false `additionalProperties`; refusals show up in practice on critique
  traffic; or the registry can price whatever model a fallback picks.
