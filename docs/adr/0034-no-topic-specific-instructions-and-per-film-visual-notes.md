# 0034. No topic-specific instructions; each film works out its own visual notes

- Status: Accepted
- Date: 2026-12-05
- Issue / PR: #152

## Context

The style test (#140) ran on one topic, "What if Earth had rings?", and the pipeline grew around it:

- **Storyboard v5 (#141)**, the prompt that writes every shot of every film, carried about 40 lines on rings: a
  worked example of ring geometry, "never name Saturn", "Earth stays Earth", rings in its motion and consistency
  rules.
- **`br sketch rings` (#149)** computed ring geometry, and nothing else.
- **`brand/looks/painterly-matte/`** held the test's rings prompts, and its style image was a ringed Earth (replaced
  by a subject-free swatch in #140).

Those rules came from real failures: words alone drew the rings as a rainbow, a spiral and a fan. But every film
received them. A film about biology or history would be told how to draw a planet's rings, which wastes the prompt
and can pull its images toward space. The user's decision: `br` holds nothing specific to one topic. A film's
story, facts, the physics of its subjects and its image prompts are all derived from its title. Films share only
the style.

The physics rule stays for every element: geometry, perspective, scale, light, shadow, motion. Only its specifics
move from the pipeline into each film.

## Options considered

1. **Keep the topic rules and add more for each new topic.** The prompt grows without bound, every film carries
   every other film's rules, and the user's rule is broken.
2. **Generic rules only.** Simple, but it loses what the rings test taught: a model must work out a subject's real
   geometry before it can describe it.
3. **Generic rules, plus per-film visual notes written before the shots.** The storyboard model first writes, for
   each recurring or impossible subject of this film, how it really looks, moves and is lit, and the wrong shapes
   image models give it. Every shot then follows the notes. The notes are saved with the storyboard, so they can
   be read and checked.

## Decision

Option 3.

- **Storyboard prompt v6** keeps v5's generic rules. Their examples come from many fields, and there's no worked
  example from one film. It asks for the visual notes first.
- **Storyboard 2.1** adds `visual_notes`: a tuple of {subject, appearance, motion, pitfalls}. The field comes before
  `scenes` in the schema, because the model writes in schema order. The gate refuses a new board without notes,
  and a scene retry or an edited retake prompt keeps them.
- **Older storyboards still read.** ADR 0008 keeps one version per contract, and ADR 0029 refused older
  storyboards outright. Here a 2.0 file is upgraded to 2.1 without notes as the store reads it
  (`contracts/upgrades.py`, applied in `ArtifactStore.load`). Productions made before the bump still rerun and
  retake. `br validate` checks files against the current contract and still refuses 2.0.
- **A test guards the prompts:** no content word may dominate the live storyboard prompts. It's a frequency rule,
  not a list of banned topics, so it catches any topic creeping in. v5 fails it.
- **`br sketch rings` is removed.** `br retake --reference` stays, because it takes any image. A layout for a
  shot can still be supplied per production.
- **`brand/looks/`** holds only the reference images the bible uses, and a test checks it. The style test's prompts
  moved to `docs/style-test/2026-12/` as its record.
- **Fixing one film's shot** is a per-production action (`br retake`, #153's `--note`, #151 after the clips), never a
  new rule in the pipeline.

## Consequences

- Good:
  - A film about any topic gets prompts with nothing from another film in them.
  - The notes show how the model understood each subject, before any money is spent on stills.
  - Old productions keep working.
- Bad / accepted costs:
  - The model must get each subject's physics right on its own. A rule that once guaranteed the rings' geometry is
    gone. A wrong note shows up at the stills checkpoint and is fixed with a retake.
  - The notes add output tokens to each storyboard call: a few hundred, at about a cent.
  - The fake providers' samples still tell a rings story. They never reach a live film; #155 makes them neutral.
- Revisit when: stills often break a subject's physics despite its notes. Then a critic could check the notes
  against the stills (keyframe QC, #124) before any rule goes back into the prompts.
