# 0029. Storyboard 2.0: each shot directs its motion, and the film has one style

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #123

## Context

The 30-second film on Kling Image 4.0 and Kling 4.0 (`earth-rings-30s`, #131) showed its subjects, but the user
still found it "AI-generated or robotic". Frame analysis traced three causes to what the storyboard gave the
models:

- **Motion was undirected.** The clip prompt was the keyframe's scene description plus a camera move, so Kling
  invented motion. A green band waved over a lake while the trees stayed frozen.
- **The models added things the narration never mentioned**, such as an aurora and searchlight-like beams.
  Neither Kling model has a negative-prompt field, and the storyboard's `negative_prompt` wasn't sent anywhere.
- **No look carried across the shots.** The new prompt rules ask for one shared style phrase, but copying a
  phrase word for word into every prompt is easy for a model to get wrong.

The contracts rule treats a newly required field as a breaking change: a major version bump and an ADR.

## Options considered

1. **Keep everything in free text.**
   - How: the storyboard model writes motion, style and exclusions into `prompt`, and the gate checks the text.
   - Pros: no contract change.
   - Cons: the keyframe and the clip need different text, and checking free text is fragile.
2. **Make them fields, and assemble the prompts in code.**
   - How: a required `motion` per shot, a required `style` for the film, and `negative_prompt` as a "must not
     appear" list. The visuals stage builds both prompts:
     - keyframe = `prompt`, atmosphere, `style` and "Must not appear: …"
     - clip = `motion`, camera move and "Must not appear: …"
   - Pros: deterministic, and testable without a model.
   - Cons: a breaking contract change.

## Decision

Option 2.
- The storyboard is now **2.0**: it adds `style` and each shot's `motion`, both required and non-blank. 1.0 and
  1.1 files are refused (ADR 0008).
- The storyboard gate also rejects a keyframe `prompt` longer than `max_prompt_words` (90, in `gates.yaml`). The
  style and the exclusions are added later and don't count.
- The prompts tell the model to put the look in `style` and the exclusions in `negative_prompt`, not into
  `prompt`.

## Consequences

- Good:
  - The clip model gets motion direction and the exclusions.
  - Every shot carries the same look.
  - The word limit is checked on every real storyboard.
- Bad / accepted costs:
  - Productions saved with a 1.0 or 1.1 storyboard can't be reused. `br run` on them stops with a
    `LibraryIntegrityError` naming the file; start a new production with `--slug`.
  - The schema file is now `schemas/storyboard.v2.json`.
- Revisit when: a video model gains a real negative-prompt field (send the list there), or a film needs more than
  one look (a style per scene).
