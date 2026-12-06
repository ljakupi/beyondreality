# 0030. The channel's look lives in the brand bible, and keyframe prompts read as cinema stills

- Status: Accepted (amended by #173: storyboard v13 drops the layered composition)
- Date: 2026-12-02
- Issue / PR: #136
- Amendment (#173): the layered composition with its leading line strung objects along a path the image model scrambled (#0024). A shot now names where its subject sits in the frame, plus one foreground and one background. The rest of this decision stands.

## Context

The v2 storyboard prompts (#123, ADR 0029) asked for "exactly what a camera at that place would record":
a stills camera and lens, a film-stock `style` the model chose for each film, and a ban on words such as
"cinematic", "epic" and "photorealistic". The films `earth-rings-30s-v2` and `moon-disappeared-30s` showed the
narration accurately, but they looked like plain stock photos. The user wants stills that are striking at first
sight.

A paid prompt test on 2026-12-02 cost $0.378 (6 stills on Kling Image 4.0, production `kf-prompt-test`). It
compared three shots, each under three prompts:

- **A:** the v2 prompt.
- **B:** A plus art direction: a small human for scale, backlight and rim light, one hero subject.
- **C:** B plus cinema-still wording: "Film still from a large-format science documentary, shot on ARRI
  Alexa 65 …", ending "cinematic, hyper-detailed, epic scale, photorealistic".

Art direction made the biggest difference. C was the most cinematic in two of three shots, so the word ban was
working against us. Describing physics ("swallowed by Earth's shadow") produced visible artefacts. The user chose
C as the channel's look.

## Options considered

1. **Keep a style chosen for each film, in the storyboard prompt.**
   - Pros: no contract change.
   - Cons: every video looks different, and the model can drift from the chosen grade.
2. **Put the channel's grade in the brand bible.**
   - How: the storyboard stage writes it into each film's `style`.
   - Pros: one recognisable look across the channel, changed in one file. The storyboard contract stays 2.0, and
     the visuals stage is unchanged.
   - Cons: a brand contract bump.
3. **Have the visuals stage read the brand bible directly**, and drop `style` from the storyboard.
   - Pros: one less field for the model to write.
   - Cons: a storyboard 3.0 breaking change, and the saved storyboard would no longer record the look its
     keyframes were made with.

## Decision

Option 2, and cinema-still prompts.

**The channel's look:**
- The brand bible is now **1.1**. It adds an optional `look.style`. The shipped grade is "Cinematic grade, rich
  contrast, cool shadows, warm highlights, fine 65 mm film grain".
- When the brand bible sets it, the v3 storyboard prompt tells the model the fixed look, and the stage replaces
  whatever `style` the model wrote with it (`storyboard.with_look`).
- Without it, the model chooses each film's style as before.

**The v3 storyboard prompts** (`storyboard.v3.md`, `scenes.v3.md`):
- ask for a hero idea in every shot, motivated dramatic light and a layered composition;
- open each `prompt` with a cinema-still lead-in, and lift the ban on "cinematic", "epic" and "photorealistic".
  "Render", "CGI", "digital art", "4K" and "8K" stay banned;
- describe what the eye sees, not the physics behind it.

ADR 0029's fields, motion rules and word limit are unchanged.

## Consequences

- Good:
  - Every video shares one look.
  - The keyframes aim for "wow" while keeping #123's literal, on-story subjects.
- Bad / accepted costs:
  - Brand bibles at 1.0 are refused until their `schema_version` says 1.1 (ADR 0008).
  - Changing the grade changes every keyframe request, so the cache misses for new productions. Saved stages are
    still reused (ADR 0019).
  - Cinema-still wording may pull toward a glossy, staged look. Keyframe QC (#124) is the check against that.
- Revisit when:
  - a model bake-off (#125) changes how much the wording matters;
  - films need different looks by pillar (a style per pillar in the brand bible).
