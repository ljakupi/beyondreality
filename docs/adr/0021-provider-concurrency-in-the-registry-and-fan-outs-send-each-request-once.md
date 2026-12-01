# 0021. Provider concurrency lives in the registry; fan-outs send each request once

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #26

## Context

The visuals stage (#26) is the first to fan out many paid calls: a keyframe and a clip per shot, fifteen or
more per video. Higgsfield accounts cap the jobs in flight by plan, so the stage needs a per-provider limit
from configuration. Two equal requests started together also race in `CallPipeline.run_job`: each reserves
budget and each submits before the cache can answer the second (#14). Finally, a shot fitted to the narration
(ADR 0020) can be longer than the 15 s the video model makes.

## Options considered

Where the limit lives:

1. **`models.yaml`, a `providers:` section** (`higgsfield: {max_concurrent: 2}`). Vendor and plan facts
   (prices, billing, clip limits) are already there, and stages already get the registry. Cons: per account,
   not per machine.
2. **A `BR_` setting.** Per machine, but needs settings plumbed into `StageContext`, and `.env.example` updated
   by hand.
3. **The stage's `gates.yaml` entry.** No plumbing, but it's per stage, not per provider, and `gates.yaml` is
   for gate thresholds.

The duplicate race: dedupe equal requests in the stage before fanning out, or make the provider layer share
or refuse a second open reservation for the same hash.

A shot longer than the longest clip: fail the gate and escalate, or ask for the longest clip and leave the edit
plan (#28) to hold the last frame.

## Decision

The limit goes in `models.yaml` (option 1), with a default of one call at a time for a provider without an
entry. `stages/fanout.py` sends each distinct request once and hands every caller the same result, under one
semaphore per provider for each attempt of the stage. A shot longer than the model's longest whole-second clip
stops the stage, naming the shot to split: `inputs()` refuses it before any call is paid for, and the gate
escalates it as a backstop. The user chose all three (the refusal before spending came out of review, and keeps
the choice to fail rather than freeze a frame).

## Consequences

- Good: one place for vendor limits. Identical shots cost one call. The over-long shot stops the run with a
  clear fix rather than a silent freeze-frame.
- Bad / accepted costs: the dedupe protects fan-outs that use `fan_out`, not every caller of `run_job`; two
  separate stages issuing the same request at once would still race. The Higgsfield limit of 2 is a
  conservative guess until the plan's limit is checked.
- Bad / accepted costs: `media/video.py` repeats the FFprobe subprocess and JSON parsing of
  `providers/probe.py`, because `media` and `providers` are sibling layers that may not import each other.
  A shared FFprobe helper below both would remove it.
- Revisit when: productions run in parallel (M14), which needs a limit shared across runs, or the provider
  layer gains a shared reservation per request hash.
