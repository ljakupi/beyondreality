# 0016. Higgsfield prices are its published starting rates, checked against `/estimate` live

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #20

## Context

The budget guard reserves each call's estimate before it starts (ADR 0010), and the estimate comes from
`models.yaml` (red line 8). The Higgsfield adapter (#20) makes keyframe stills and image-to-video clips.
Higgsfield's API docs publish no per-model price table. The only figures are the "starting rates" in its API
announcement: $0.0032 an image for Soul 2, $0.112 a second for Kling 3.0 and $0.042 a second for Kling 2.5. It
adds that rates "vary with resolution and audio". Its responses report no cost. It does offer a free
`POST /estimate/{endpoint}` that takes the same body as the generation and answers the account's price in USD.

A price in the registry that is lower than Higgsfield's real price would make the ledger under-count, so
the budget would let more through than it should.

## Options considered

1. **Registry prices from the starting rates, checked live.** `models.yaml` holds the published rates. The
   ledger records them as estimates. The live smoke test asks `/estimate` for the requests it makes and fails
   if a registry price is lower.
   - Pros: prices stay in one file. No extra call at runtime. Offline tests and budget checks need no network.
   - Cons: the registry can lag a price rise until someone runs the live test. A request shape the smoke test
     doesn't make (a 1080p still, a 15 s clip) isn't checked.
2. **Ask `/estimate` before every job,** and reserve the higher of it and the registry price.
   - Pros: each reservation matches the account's real price, whatever the resolution or length.
   - Cons: an extra HTTP call per job, and prices partly outside `models.yaml`. The budget check then needs
     the network, and a failing estimate endpoint would block generation.

## Decision

The user chose option 1. The registry entries `higgsfield_image` and `higgsfield_video` carry the starting
rates. `tests/providers/higgsfield/test_live.py` compares them with `/estimate` before each paid call. Clips
are requested with sound off, the cheaper setting.

## Consequences

- Good:
  - prices live in one place
  - generation and budget checks need no extra call
  - one live run tells us when the registry is behind
- Bad / accepted costs:
  - 1080p stills and longer clips may cost more than the registry says until the live test or a bill shows it
  - the smoke test checks only a 720p still and a 3 s clip
- Revisit when: the live test finds a registry price below `/estimate`, a bill differs from the ledger, or
  Higgsfield publishes a per-resolution price table. Then correct `models.yaml`. If prices keep moving, switch
  to option 2.
