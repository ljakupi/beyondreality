# 0022. The music gate checks the bed's licence terms, and lets a fake's bed through only offline

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #27

## Context

Gate 9 must confirm a music bed's "licence row is captured" (stage table). Three facts get in the way:

- The gate runs before anything is saved. The runner writes the `assets` and `licences` rows only after the
  gate passes, in the transaction that saves the artifact (ADR 0020). Stages and gates never touch the
  database.
- What the runner records comes from the `LicenceTerms` on the bed's `GeneratedMedia`. `AssetStore` captures
  them whenever they're present.
- A fake's media has no licence by design (ADR 0011), so it can never be published. `br run --offline` must
  still pass every gate, and the issue asks for a test that a missing licence fails.

## Options considered

1. **The gate checks the terms the bed carries, and `offline` tells it when a missing licence is expected.**
   - How: the `Music` artifact records each bed's terms (provider, URL, version, `commercial_ok`), copied from
     the media. `RunSetup` and `StageContext` carry `offline`, which the CLI sets from settings. Missing
     terms fail online and pass offline; terms that forbid commercial use fail in both.
   - Pros: the gate checks exactly what becomes the `licences` row, the fakes stay as they are, and the check
     runs on every real bed.
   - Cons: one more field on the context, and a gate that behaves differently offline.
2. **Fakes carry placeholder terms** (`commercial_ok: false`).
   - Pros: the gate has one code path.
   - Cons: it breaks the rule that `licence is None` means a fake's media, which the runner relies on to
     record no maker. It writes fake `licences` rows to the database. And the offline gate would fail on
     `commercial_ok` anyway, so it would need its own exception.
3. **Check licences later, in QC's rights ledger (stage 12).**
   - Pros: no context change.
   - Cons: an unlicensed bed is found only after the edit and the render, and it doesn't meet #27's
     acceptance criterion.

## Decision

We choose option 1. The bed's terms are the licence row in waiting: the runner always records them when the
artifact is saved, so checking them in the gate checks the row before it exists, without the gate touching
the database.

Licence problems escalate (`GateResult.escalate`) instead of regenerating, because a new take from the same
provider comes with the same terms.

## Consequences

- Good:
  - Every music bed made online is checked for commercial terms before it's saved.
  - The fakes and ADR 0011's "no licence, never published" rule are unchanged.
  - Later media stages (SFX, and visuals once its licence is gated) can use the same `offline` flag.
- Bad / accepted costs:
  - `offline` describes the providers, not the media. An artifact saved by an offline run is reused online
    (ADR 0019) without being gated again, so a fake's bed can sit in a production that later runs online.
    That already applies to every stage's media; QC's rights ledger (stage 12) and the publish gate are the
    backstop.
- Revisit when:
  - a run mixes fake and real providers, at which point the flag should move onto the media itself; or
  - the runner gates reused artifacts again.
