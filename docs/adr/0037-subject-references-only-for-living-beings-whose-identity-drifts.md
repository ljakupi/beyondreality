# 0037. Subject reference stills only for living beings whose identity drifts

- Status: Accepted
- Date: 2026-12-06
- Issue / PR: #172

## Context

ADR 0035 gives every recurring subject a reference still, sent with each shot that lists it. It came from a person drifting between shots: in #0014 and #0015 the same woman's face, skin tone and shirt changed.

In #170's check (#0024, `photosynthesis-v13`), every shot of the film's lemon leaf traced the leaf's reference still: the same pose, the same position in the frame, the same crop, even the same cut stub on the twig. sh4 asked for the leaf nearly edge-on, to show "a leaf spreads wide and thin". Five takes all came back in the reference's face-on pose:
- the storyboard v11 prompt;
- a simpler edge-on prompt;
- a prompt with light shining through the leaf;
- two takes with an added sentence, "Follow this shot's own angle, pose, position and framing, not those of @image_N" (PR #174, closed unmerged).

The control was the same prompt with only the look's style swatch and no leaf reference (`library/0013-try/images/try-ebd1167f.png`). The leaf got its own side view and stayed the right species, held by its note's words and the species rule (#166). The image model, Seedream's edit endpoint, treats a lone-subject reference as an image to keep. Words don't override that. The woman's shots vary only because their prompts describe very different poses.

## Options considered

1. **Tell the image model to keep the shot's own view** (PR #174). Code only, but it made no difference in two takes, and it adds words to every prompt.
2. **A multi-view reference sheet**, showing the subject from several angles on one canvas so no single layout can be copied. Code only, but it risks the doubled subject that #158 had to fix (a reference that shows the subject more than once), and it costs the same for subjects that don't need it.
3. **Drop subject references.** This is the simplest, but the woman drifted without them (#0014, #0015).
4. **Send a reference only where identity drifts.** Each visual note says whether it needs one (storyboard 2.3 `VisualNote.reference`). It's true for a person or animal whose face, markings, hair or clothing must match across shots, and false for objects, plants, places, materials and phenomena, which their words hold.

## Decision

We choose option 4. A reference still is worth its cost only where words can't hold an identity, and the evidence says that's people and animals, not things. The storyboard model decides per note, because it knows what each subject is. Code doesn't guess from the subject's name.

- **Contract:** storyboard 2.3 adds the required `VisualNote.reference: bool`. A saved 2.2 file upgrades with `reference: true` on every note, so a production made before this keeps its reference stills, and its reruns and retakes send the same requests.
- **The keyframes stage:** `stills.recurring_subjects` keeps only notes with `reference: true`, so the keyframes stage and the dry run make reference stills only for those. Retakes and visuals retries send the references saved in the Keyframes artifact, so they keep whatever the keyframes stage made.
- **Prompts:** storyboard v12 and scenes v11 explain the field. The three example notes (an organ, a storm, a river) set it to false.

This amends ADR 0035: its mechanism stays, and only which subjects get a reference changes.

## Consequences

- Good: objects, plants and places take each shot's own view, so a shot can show its subject from the angle the line needs.
- Good: films with no living recurring subject make no reference stills, which saves about $0.11 per subject.
- Bad / accepted costs:
  - an object whose look drifts between shots (a machine, a vehicle) now relies on its words alone;
  - the storyboard model can mark a note wrongly, and nothing checks it;
  - a person or animal with a reference may still have its pose copied when a shot describes it much as its reference shows it;
  - a 2.2 production whose keyframes haven't run yet upgrades with a reference for every note, so it still makes object references when it resumes; only a new storyboard gets the new behaviour;
  - the storyboard's "One design for a recurring subject" rule, and the note's `appearance`, still ask for the subject's place in the frame. For an object that pulls shots toward one layout in words. That's for #173 (plain shot prompts).
- Revisit when an object visibly drifts between shots, or a living subject's pose is copied against its shot. A reference that keeps identity without layout (such as a multi-view sheet, option 2) would then be worth testing.
