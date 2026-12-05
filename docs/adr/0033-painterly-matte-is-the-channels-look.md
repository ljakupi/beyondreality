# 0033. Painterly matte is the channel's look, guided by a subject-free style swatch

- Status: Accepted (its wording amended by [0036](0036-painted-close-shots-wording-look-exclusions-and-no-micro-detail.md))
- Date: 2026-12-05
- Issue / PR: #140

## Context

ADR 0032 made looks named entries in the brand bible so the channel could compare illustrated looks against the
realism films (#0005, #0008). The style test (#140) planned four 30-second films of "What if Earth had rings?",
one per illustrated look, within $100 of live spend:

- luminous flat;
- painterly matte;
- retro sci-fi;
- stylised 3D.

After the style frames (production `style-frames`, #0009), the user preferred the painterly frames
try-5b612a6f and try-e4fd4f94. try-5b612a6f became the style frame, and Seedream's try-7aa9c7c6 won the
reference test made from it. They chose to take that look
through the whole pipeline before deciding on the others. The film (`earth-rings-painterly`, #0012, render
master-2e0ef57f) mostly satisfied them. One shot (sh3) drew the rings as a fan of streaks, and fixing a shot
once its clip exists is #151.

The run exposed a second problem. The painterly reference image was a ringed Earth, and it's sent as `@image_1`
with every still of the look, so one film's subject could leak into every other film. The user's rule: every
film starts from scratch and shares only the style (#152 makes the rest of the pipeline generic too).

## Options considered

1. **Finish all four films, then choose.** That was the plan, but it costs about $24 more on Kling clips to
   judge looks the user had already ruled against at the style-frame stage.
2. **Choose painterly matte now and drop the untried looks.** That ends the test at about $13, and the bible holds
   only real choices.
3. **Keep the untried looks defined but unused.** They cost nothing, but they're placeholders: no references,
   no tested models. They'd suggest choices nobody has judged.

For the reference image:

1. **Keep the ringed-Earth frame.** It's proven to carry the painting, but its subject leaks.
2. **No reference, style in words only** (text-to-image). Nothing leaks, but the style drifts between shots.
3. **A subject-free swatch.** Made from the old frame on the reference model, asking for its technique only.

## Decision

**Painterly matte is the channel's look.** It's `default_look` in the brand bible. Realism stays defined, because
the realism productions keep the look they were made in. Luminous flat, retro sci-fi and stylised 3D are removed
with their prompt files.

**The look's reference is a subject-free swatch** (`brand/looks/painterly-matte/style.jpg`, from try-c45920cc).
It's one abstract canvas showing the brushwork, the blue-black to teal to gold palette and soft light, with no
objects, horizon or sky bodies. It was made from `swatch-prompt.txt` (now in `docs/style-test/2026-12/`, #152) with the old frame as the style source, and
the user judged it sufficient. It's a single canvas, not a grid of studies, because the model copies a
reference's composition too.

**The models, with their evidence:**

- **Images: Seedream 5.0 edit** (`higgsfield_image_references_seedream`, $0.108 a still). In the reference test it
  kept the frame's painting best: try-7aa9c7c6, against Kling edit's b7ab8004.
- **Clips: Kling 4.0** (`higgsfield_video`, $0.1879/s). In the shoot-out (production `shoot-out`), Seedance 2.5
  (try-0a5abcf0, $3.26 for 5 s) came out slightly sharper than Kling 4.0 (try-f95d8420, $0.94). The user chose
  Kling because the difference was small: a 30 s film costs about $7 in clips on Kling and about $23 on Seedance.

**Spend on the test: $13.60 of $100**, from `br cost` per production:

- style frames: $0.9990;
- the shoot-out: $4.1985;
- the swatch: $0.1080;
- the painterly film: $7.8763;
- realism stills for the storyboard v5 check (`earth-rings-30s-v5`): $0.4202.

## Consequences

- Good: new films are painterly by default, with no `--look` needed.
- Good: a film's own subject never reaches another film through the style image.
- Good: the bible lists only looks that have been made and judged.
- Bad / accepted costs:
  - The other illustrated looks were never seen as films. Bringing one back means writing its look sheet
    again (it's in git history) and paying for its frames and a test film.
  - A painted look can still go wrong on geometry: sh3's rings came back as a fan of streaks. Physics stays
    a rule for every look. Specifics are worked out per film (#152), and a bad shot is fixed with
    `br retake` (#153, #151).
- Not yet proven: Seedream won the reference test with the old ringed-Earth frame. No still has been made
  with the swatch as `@image_1`, so the next film's stills checkpoint is its first real test. If the
  painting drifts, the swatch is remade before the look changes.
- A look's reference isn't versioned per production. Replacing `style.jpg` changes what a regeneration
  (a retry or retake) of an older painterly production sends. Only #0012 is affected, and it's finished.
- Revisit when: viewers' retention or comments suggest the painted look doesn't hold attention; when Seedance's
  price falls near Kling's; or when a different image model keeps the swatch's style better.
