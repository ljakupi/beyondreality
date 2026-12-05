# The style test, December 2026 (#140)

These are the prompts the style test sent, kept as its record. ADR 0033 tells the story and gives the results.
They were written for one topic, "What if Earth had rings?", so they don't belong in `brand/`, which holds only
what every film shares (#152). Nothing in the pipeline reads them.

| File | What it made |
| --- | --- |
| `style-frame.txt` | The painterly look's first style frames, on the text-to-image model (production `style-frames`). |
| `test-shot.txt` | A rings shot in the look, for the image-model reference test. |
| `physics-shot.txt` | The rings shot with its geometry spelled out, after the first takes drew a rainbow. |
| `shootout-motion.txt` | The motion line for the video shoot-out: Kling 4.0 against Seedance 2.5 (production `shoot-out`). |
| `swatch-prompt.txt` | The subject-free style swatch, now `brand/looks/painterly-matte/style.jpg`. Its "no rings" exclusions are there because the old reference showed a ringed Earth. |
| `retakes/earth-rings-sh1.txt` | sh1 of `earth-rings-painterly` (#0012), retaken with a computed ring layout as `@image_2`. |

The prompts of the three looks that were dropped (luminous flat, retro sci-fi, stylised 3D) are in git history,
before #154.
