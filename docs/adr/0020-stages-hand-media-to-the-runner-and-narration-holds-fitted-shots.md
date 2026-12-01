# 0020. Stages hand media to the runner in `Made`; the narration artifact holds the fitted shots

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #25

## Context

The narration stage (#25) is the first stage that makes media: one WAV per spoken part. Stages never write to
the library or the database (`.claude/rules/stages.md`, enforced by `lint-imports`), yet every generated file
needs an `assets` row with its path, SHA-256 and licence, captured when the artifact naming it is saved. The
runner saved exactly one artifact per stage and nothing else. Visuals (#26) and music (#27) will need the same.

The stage also retimes the storyboard's shots to the real narration. Those fitted timings have to live
somewhere that visuals and the edit-plan compiler (#28) can read.

## Options considered

1. **`run` returns `Made(artifact, media)`.** A stage that makes media wraps its artifact with `NamedMedia`
   (library name, the `GeneratedMedia`, the model's registry key). `StageSpec.attempt` treats a bare artifact
   as `Made(artifact)`, so text stages don't change. The runner registers the media with `AssetStore` in the
   transaction that saves the artifact, and only once the gate has passed. Pros: the licence and maker travel
   with the file; no stage touches the store. Cons: `run`'s return type is now a union.
2. **The runner derives the files from the artifact.** The artifact already names each file's SHA-256, and the
   cache can find the blob. Cons: the licence terms and the model that made the file are lost, and we must
   capture licences for every generated asset.
3. **A media collector on `StageContext`.** Cons: mutable state on a frozen context, easy to leak between
   attempts.

For the fitted shots:

1. **In the narration artifact (`shots`: id, at_s, duration_s).** The storyboard stays the plan.
2. **A retimed storyboard saved as storyboard v2.** Downstream reads one artifact, but the run-reuse logic
   (ADR 0019) would then hand on v2 as "the storyboard", blurring the plan with the fitted result.

## Decision

Option 1 in both cases, confirmed by the user. Media names carry a short hash
(`audio/narration-<part>-<sha8>.wav`), so a regenerated take never collides with a name already holding other
bytes. Media from a fake (no licence) is registered without a maker, as `AssetStore` already expects.

## Consequences

- Good: stages stay free of I/O; assets and the artifact that names them are saved atomically; a failed gate
  registers nothing. Visuals and music reuse the same path.
- Good: the storyboard remains the plan the narration was gated against; the fitted timings sit next to the
  audio they came from.
- Bad / accepted costs: visuals and the edit plan read two artifacts (storyboard for prompts, narration for
  timings). A retimed shot can stretch past the video model's clip limit, which the storyboard gate no longer
  sees; visuals (#26) or a later gate has to handle it.
- Revisit when: M5's `stage_runs` (#35) records attempts and their media, or a stage needs to save more than
  one artifact.
