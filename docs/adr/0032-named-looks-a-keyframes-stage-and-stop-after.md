# 0032. Named looks in the brand bible, a keyframes stage of its own, and `br run --stop-after`

- Status: Accepted
- Date: 2026-12-04
- Issue / PR: #139

## Context

ADR 0030 gave the channel one look: a grade in `look.style`, and a cinema-still lead-in that the storyboard model
wrote at the start of every keyframe prompt. The user now wants to compare illustrated looks in the spirit of
Kurzgesagt (#140) against the realism films, and pick one. Each look needs its own wording, its own reference
images (#138), its own image and video models, and much livelier motion. #123's motion rules keep photoreal clips
from glitching, but they make an illustrated film feel like stills with a slow zoom.

Comparing looks also means reviewing each look's stills before any clip is paid for. Until now the visuals stage
made each shot's keyframe and then its clip in one stage. That stage saved nothing until every clip was made.

## Options considered

1. **Looks as files of their own** (`brand/looks/<name>.yaml`), loaded beside the bible.
   - Pros: the bible stays short.
   - Cons: a second loader and a second contract to keep in step, and `br brand check` would have to find them.
2. **Named looks inside the brand bible** (`looks:` and `default_look`), bumping the contract to 2.0.
   - Pros: one file, one contract, and `br brand check` already validates it.
   - Cons: a breaking contract change.

For stopping after the stills:

3. **A flag on the visuals stage** that makes stills and skips clips.
   - Cons: the runner saves an artifact only when a stage passes, so the stills would have no artifact. Reusing
     them would depend on the response cache, which the dry run can't see.
4. **Keyframes as a stage and artifact of their own**, plus a generic `--stop-after <stage>`.
   - Pros: ADR 0019's "skip saved stages" does the reuse. A rerun makes the clips with no image calls, and its
     estimate shows the stills at $0.
   - Cons: a retry of a clip can't redo its still from inside the keyframes stage.

For the production's look:

5. **Read the look from the command line every run.**
   - Cons: a rerun without `--look` would switch to the default, and its clips wouldn't match the saved stills.
6. **Record it on the production** (`productions.look`).

## Decision

Options 2, 4 and 6.

- **Brand bible 2.0** (`contracts/brand.py`) drops `look.style` and adds named `looks` and a `default_look`.
  - Each `FilmLook` has:
    - `style`;
    - `lead_in`;
    - `references` (images under `looks/<name>/`, which the lead-in or style names `@image_1`, `@image_2`…);
    - `motion` (`restrained` or `animated`);
    - `image_model` and `video_model`.
  - The realism look of ADR 0030 is `cinematic-realism`, the default.
  - `br brand check` checks that:
    - each reference file exists;
    - each model is in `models.yaml` and makes the right kind of media;
    - only a reference-image model (one with `max_images`) gets references, at least one and within its cap.
- **The production records its look.**
  - `productions.look` is a nullable column. A data revision fills it in as `cinematic-realism` for every production
    with a folder.
  - A new production stores `--look`, or the default without it.
  - A rerun keeps the stored look. A production without one (`br new`) gets it on its first `br run`.
  - A different `--look` is refused, as a different `--minutes` is.
- **The lead-in is code's.**
  - The keyframes stage puts the look's lead-in in front of every still's prompt (`stages/shot_prompts.py`), so
    the storyboard's word limit (still 90) no longer counts it.
  - The storyboard gate flags a prompt that opens with the lead-in again.
- **Storyboard v4** (`storyboard.v4.md`, `scenes.v4.md`):
  - shows the model the lead-in and the fixed style;
  - keeps #123's restraint for a `restrained` look, and directs action and performance for an `animated` one;
  - varies the scale cue from shot to shot;
  - sets the medium from the look, not from fixed photographic wording.

  The look's video model also sets the storyboard's clip limits.
- **Keyframes** (`stages/keyframes.py`, `Keyframes` 1.0 saved as `images/keyframes.v1.json`) run between the
  storyboard and narration.
  - Every still is asked of the look's image model with its references.
  - Because they run before narration, `--stop-after keyframes` pays for nothing past the stills.
  - Narration's shots are always the storyboard's (its gate checks this), so the stills fit the fitted shots.
- **Visuals** animate the saved stills on the look's video model. A retry still redoes a failing shot from a new
  still: the video endpoints take no seed, so the same still would bring back the cached clip. The `Visuals`
  contract is unchanged.
- **`br run --stop-after <stage>`** runs the pipeline up to that stage, and the dry run follows it too.

## Consequences

- Good:
  - A look is one block in the bible, so #140's four looks are data, not code.
  - Reviewing stills costs only the stills. The rerun reuses them at $0, as the estimate shows.
  - The keyframe prompt has about 22 more words for the subject.
- Bad / accepted costs:
  - Brand bibles at 1.1 are refused until they move `look.style` into a look (ADR 0008).
  - A production finished before this change has no keyframes artifact. Rerunning it makes its stills again (the
    lead-in now comes from code, so the requests differ from the cached ones). The estimate shows that cost
    before anything is spent.
  - A production started before this change whose v3 storyboard is saved but whose visuals aren't reuses that
    storyboard ungated. Its prompts already open with the old lead-in, so its stills would carry the lead-in twice.
    Run such a topic under a new `--slug`.
  - Realism's lead-in is now fixed ("… shot on ARRI Alexa 65:"). v3 let the model change the camera for each shot.
    v4 lets the model name a lens and vantage right after it.
- Revisit when:
  - keyframe QC (#124) gates the stills;
  - the channel settles on one look (#140) and the others become history;
  - a look needs a field this one lacks (a negative style, a seed policy, a per-look shot length).
