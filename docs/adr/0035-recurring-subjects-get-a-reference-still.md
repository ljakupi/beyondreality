# 0035. Recurring subjects get a reference still, sent with every shot that lists them

- Status: Accepted (which subjects get a reference amended by [0037](0037-subject-references-only-for-living-beings-whose-identity-drifts.md))
- Date: 2026-12-05
- Issue / PR: #158

## Context

The storyboard writes a visual note for each recurring or impossible subject (ADR 0034), and every shot that shows the subject is meant to follow it. Words alone don't hold an identity.

In the photosynthesis tests, the same woman drifted between shots:
- In #0014, her face, skin tone and shirt changed.
- In #0015 (sh4), her forearms were green but her face was ordinary. The shot's prompt kept only part of the note.

The look's image model (Seedream 5.0 edit) takes up to 10 reference images, and the look's style swatch is already `@image_1`.

## Options considered

1. **Words only, written more strongly.** Free. But it has already failed twice, because an image model can't keep a face from a description.
2. **Find a subject in a shot by matching the note's name in the prompt text.** No contract change. But it misses a shot that says "she", "his hand" or another wording, and those shots would drift silently.
3. **Each shot lists the subjects it shows (`subjects`), and code sends one reference still per recurring subject.**
   - Reliable, and the gate checks every listed name against the notes.
   - It costs one still per recurring subject, a contract bump (storyboard 2.2) and a prompt version.
4. **A separate stage and artifact for the references.**
   - A cleaner checkpoint.
   - But a reference and the stills built from it would live in two artifacts that a retake must keep in step.
5. **Have the LLM write the reference prompt.** More expressive, but another text call and another prompt to keep generic. The note already holds the description.

## Decision

Option 3:
- **The links:** the storyboard (v8, contract 2.2) lists each shot's `subjects`, by the notes' exact names.
- **The references:** the keyframes stage first makes one reference still for each subject listed by two or more shots. Code builds its prompt from the note: the look's lead-in, the subject and its appearance, the subject shown whole and alone against a plain backdrop, and the film's style.
- **The shots:** each shot that lists a subject sends that still after the look's references, and its prompt names it ("Keep … identical to `@image_n`").
- **Where they're saved:** in the Keyframes artifact (1.1 `references`), so retakes and visuals reuse them, and a reference and its stills stay one version.
- **When it's skipped:** a look whose image model takes no references makes none.
- **What's reused:** older 2.1 storyboards and 1.0 keyframes are upgraded on read, with no subjects and no references (ADR 0034's path).

## Consequences

- Good:
  - A recurring subject keeps its face, colouring and clothes across shots. The reference also carries the parts a shot's words leave out, such as the sh4 face.
  - It's generic: it's driven by the film's own notes.
  - The dry run prices the references, because it runs the same stage.
- Bad / accepted costs:
  - One extra still per recurring subject, about $0.11 each on the painterly look.
  - If a reference comes out wrong, every shot inherits it. `br retake <slug> --subject NAME` (#162) redoes the reference and its shots together.
  - A shot that forgets to list a subject loses the reference.
- Revisit when:
  - an image model holds an identity from text alone;
  - films have more recurring subjects than the model's reference limit allows;
  - reference stills turn out to steer the composition more than the identity.
