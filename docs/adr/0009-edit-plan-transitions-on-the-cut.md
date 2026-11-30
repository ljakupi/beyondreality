# 0009. Edit plan transitions sit on the cut and use clip handles

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #12

## Context

`edit_plan` v1 (`brstudio/contracts/edit_plan.py`) is the timeline every editor renders. Its picture track `v1` is a
row of clips, and a clip may end in a transition (a crossfade or a dip to black). The contract has to say how a
transition relates to clip positions, because every consumer depends on it:
- the compiler (#28), which places clips against the narration timings
- the FFmpeg adapter (#29), whose `xfade` filter overlaps two inputs
- the timeline export (#52), which Premiere must import cleanly

Issue #12 asks for `v1` to be sorted and contiguous, with no overlaps.

## Options considered

1. **Transitions sit on the cut.**
   - Clips butt up exactly: each starts where the last one ends.
   - A transition is centred on the cut and must be shorter than both neighbouring clips.
   - A crossfade shows half its length of each clip's source beyond the cut (the handles). A dip to black fades
     each clip within its own frames.
   - Pros: the film lasts exactly the sum of its clips, so syncing shots to narration stays simple, and "contiguous"
     is a plain check. It is how Premiere and most NLEs apply transitions, so the OTIO/FCP XML export maps directly.
   - Cons: an editor needs spare source frames on both sides of a crossfade, and FFmpeg's `xfade` has to be fed
     clips extended into those handles.
2. **Overlapping clips.**
   - The next clip starts at the previous end minus the transition's length.
   - Pros: maps one-to-one onto FFmpeg's `xfade` offsets, and needs no handles.
   - Cons:
     - "Contiguous" then depends on each transition, so the check gets harder.
     - The film is shorter than the sum of its clips, so every transition shifts all later shots against the
       narration.
     - The timeline export would have to convert back to cut points for Premiere.

## Decision

We choose option 1. It keeps the timeline a simple sequence of cuts that narration timing, the review and every
editor share. It is also what the issue's "contiguous, no overlaps" asks for. The user approved option 1 in the
#12 plan.

The contract enforces what it can see:
- Transitions are shorter than both neighbours (from the plan).
- The last clip can't crossfade (from the plan).
- A crossfade's incoming clip starts at least half the transition into its source (`in_s` ≥ duration ÷ 2). This
  rule came out of writing this ADR during the #12 review, and the user confirmed it before merge.

The frames needed after the outgoing clip's `out_s` depend on the source file's length, so gate 10 checks them
against the asset. That check is an acceptance criterion of #28.

## Consequences

- Good: clip positions never depend on transitions. A plan can switch a cut to a crossfade without retiming
  anything, and the FCP XML export carries transitions as Premiere expects.
- Bad / accepted costs:
  - The compiler (#28) must leave handles: start an incoming clip at least half a crossfade into its source, and
    end an outgoing clip half a crossfade before the source ends. Generated clips are short, so this costs a little
    usable footage per crossfade.
  - The FFmpeg adapter (#29) has to trim each clip with its handles and set `xfade` offsets itself, rather than
    copying positions straight from the plan.
- Revisit when: generated clips routinely have no spare frames around the chosen range. If so, crossfades would
  fall back to dips to black. Also revisit if an editor we adopt can only express overlapping clips.
