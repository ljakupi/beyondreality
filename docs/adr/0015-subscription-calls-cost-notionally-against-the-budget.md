# 0015. Subscription calls are recorded at a notional price that counts toward the budget

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #18

## Context

ElevenLabs (narration and forced alignment, #18, and later music and SFX, #19) is paid for by a
monthly plan, not per call. The registry marks such models `billing: subscription`, and the plan says
their calls are "recorded as notional cost in the ledger". The ledger is the only record of spending
(ADR 0007), and the budget guard sums every `provider_calls.cost_usd` against `productions.budget_usd`
(ADR 0010). So we had to decide whether a notional cost counts toward a production's $20 budget, which the
implementation plan describes as API spend, with subscriptions as "monthly overhead".

Rough size: 15 minutes of narration is about 15,000 characters, which is $1.20 at the $0.08 per 1K list price.
Retakes and alignment add cents.

## Options considered

1. **Record the notional price in `cost_usd`, and let it count toward the budget.**
   - Pros: no schema change, and the pipeline and guard stay as they are. The budget also stops a
     runaway retry loop from burning the plan's credits, which are finite.
   - Cons: a production's spend overstates its marginal cash cost by the notional share, and
     `br cost` doesn't separate notional from metered spend.
2. **Record it, but leave it out of the budget.** Add a `billing` column to `provider_calls`, have
   `spent()` skip subscription rows, and show them apart in `br cost`.
   - Pros: the budget measures cash only, matching the plan's "monthly overhead" wording.
   - Cons: a migration and changes to the ledger and the guard. A loop on subscription calls would be
     limited only by the plan's quota.
3. **Record $0.**
   - Pros: simplest.
   - Cons: it drops the figure the issue asks for, and the cost of a production's narration can't be seen.

## Decision

The user chose option 1. Subscription calls go through the pipeline like any other. Their estimate is the API
list price for the units used (characters spoken, seconds aligned) and is recorded with `cost_source`
`estimate`, since ElevenLabs reports no usage in its responses.

## Consequences

- Good:
  - one code path for every provider
  - the budget guards plan credits as well as cash
  - narration's share of a production is visible in the ledger
- Bad / accepted costs:
  - about $1–2 of each $20 budget goes to notional narration cost
  - `br cost` doesn't yet split notional from metered spend; the model (and so its registry `billing`)
    tells them apart
- Revisit when: notional costs crowd out metered spend in real productions, or the plan's credits run
  out mid-month. Then move to option 2.
