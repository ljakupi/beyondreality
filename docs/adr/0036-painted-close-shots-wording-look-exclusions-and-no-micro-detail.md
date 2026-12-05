# 0036. Painted close shots: the look's wording, its own exclusions, and shots without micro-detail

- Status: Accepted
- Date: 2026-12-05
- Issue / PR: #157

## Context

[ADR 0033](0033-painterly-matte-is-the-channels-look.md) made painterly matte the channel's look. Its stills come from Seedream, guided by a style swatch with no objects in it. Wide shots came out painted. Close shots often came out as near-photographs with a light paint texture:
- #0014's sh1 (a cuff and forearm) and sh5 (walking shoes);
- sh2 (a forearm) in #0016 and #0017.

Three likely causes:
- The swatch is painted sky, so it shows the palette and the light but not how a painter handles skin, cloth or leather up close.
- The style asked for "epic scale", which a close-up can't deliver.
- The storyboard's shot text asked for microscopic surface detail, such as "fine hairs stand out", "loose flax fibres" and "scuffed leather". The image model renders that kind of detail as a photograph, whatever the style says.

A same-seed test on #0014's sh1 and sh5 compared the options (`br try still`, 7 Seedream stills, about $0.76; production `try`, `library/0013-try`).

## Options considered

1. **Stronger wording only (B).** The style and lead-in were reworded to put the medium first: "An oil painting on canvas, not a photograph", with every surface built from brushstrokes, simplified planes and soft painted edges, and no "epic scale". Photographic detail was added to the "Must not appear" list (try-82bebf31, try-d4cae388).
   - Pros: no new reference image, so nothing can leak between films.
   - Cons: it only got halfway. The background turned painted, but the hands, skin and shoes stayed photographic.
2. **B plus a second swatch (C).** The extra reference was a painted study of plain shapes: a plaster sphere, a folded cloth and a wooden block (try-6e89ce65; stills try-699bdd98, try-1bf5350b).
   - Pros: it shows the model how to paint forms, and sh1 came out clearly painted.
   - Cons: the swatch's cloth turned up in sh1 as a large drape. This is the leak ADR 0033 avoided by keeping objects out of the swatch. It also costs a reference slot.
3. **B plus shot text reworded by form, light and colour, without micro-detail (D)** (try-2e073372, try-f2b4cad0).
   - Pros: both shots came out clearly painted, and sh5 was the most painted of all the stills.
   - Cons: it needs a new storyboard prompt version. A retake of an older production keeps that production's saved shot text. One take had two content mistakes (a leaf sprig on the arm, a malformed hand), which look like that take's accidents rather than an effect of the wording.

## Decision

We adopt B and D, and not C. The user chose this on 2026-12-05.

- **The painterly look's wording.** The brand bible's `painterly-matte` look takes B's `style` and `lead_in`.
- **The look's own exclusions.** A look can name what no still may show: an optional `avoid` field on `FilmLook`, brand bible contract 2.1. `shot_prompts` adds it to every keyframe's and reference still's "Must not appear" list, after the shot's own exclusions. The painterly look avoids "a photograph, photorealistic rendering, crisp photographic texture, individual hairs or pores, shallow-focus lens blur".
- **Shots without micro-detail.** Storyboard v9 and scenes v8 add a rule, "Painted forms", to the branch for non-photographic looks. A shot describes forms, light and colour as a painter would set them down, not microscopic surface texture. A close shot stays close and reads as a painted study. The photographic branch is unchanged.
- **No second swatch.** A swatch with objects in it leaks into films. B and D together reached a clearly painted result without one; B alone got only halfway.

## Consequences

- Good:
  - Close shots in the painterly look are painted, not photographed.
  - The wording stays generic, with nothing about any one topic (ADR 0034).
  - The realism look is untouched: its look has no `avoid`, and the storyboard rule sits only in the branch for non-photographic looks.
- Bad / accepted costs:
  - A retake of a production made before this change keeps its saved storyboard. It reuses that storyboard's `style` and shot text, and only the look's lead-in and `avoid` apply. A film that wants the full effect needs a new production.
  - The shot text carries less fine texture, which a painted look doesn't need.
- Revisit when:
  - close shots still drift photographic across several films;
  - a look needs a texture the storyboard rule now rules out;
  - an object-free way to show painted forms becomes available, which would make C worth retrying.
