# 0031. Reference images and end frames on Higgsfield; Seedance 2.5 added, Cinema Studio left out

- Status: Accepted
- Date: 2026-12-04
- Issue / PR: #138

## Context

The user wants to compare illustrated looks, in the spirit of Kurzgesagt, with real animation instead of stills
that only zoom (#140). That needs two things the adapters couldn't do:

- **Keep one style and one subject across shots.** Text alone drifts from shot to shot, so every keyframe needs
  the same style frame or character sheet as a **reference image**.
- **End an action where the storyboard wants it.** A clip needs a defined **end frame** as well as its first.

`ImageRequest` was text only, and `VideoRequest` took one keyframe. The API contracts, read 2026-12-04 at
`dash.higgsfield.ai/models/<model id>/llms.txt` and in docs.higgsfield.ai:

- **Kling Image 4.0 edit** (`kling-image/v4.0/edit`): `prompt`, `image_urls` (1–10, JPG or PNG, at least 300 px a
  side, named `@image_1`… in the prompt), `resolution`, `aspect_ratio`. $0.063 at 2k, the same as today's stills.
- **Seedream 5.0 Pro edit** (`bytedance/seedream/v5.0/pro/edit`): the same body shape. $0.108 at 2k.
- **Kling 4.0 image-to-video**, the shipped clip model, already takes `end_image_url`.
- **Seedance 2.5 image-to-video** (`bytedance/seedance-2.5/image-to-video`): `image_url`, `end_image_url`, 4–30
  s, `resolution`, `bitrate_mode`, `generate_audio` (on by default). Reviewers rate it best for stylised motion.
  It costs **$0.6518 a second at 1080p**, about 3.5 times Kling 4.0. Its $0.1177 "from" price is for 480p.
- **Cinema Studio 4.0** (`higgsfield/cinema-studio/4.0`): references only, with no start-frame field, and 480p or
  720p.
- **Nano Banana Pro and GPT Image** still aren't on the API (ADR 0027).

Inputs reach Higgsfield as URLs: a presigned upload, as the keyframe already does (`POST
/files/generate-upload-url`, then a `PUT`). The upload slot expires after an hour. How long the public URL lasts
isn't documented.

## Options considered

1. **One body format per model family, with inputs named by role.** A `reference_image` still format, shared by
   both edit models, and a `seedance` clip format. `kling_resolution` gains the optional end frame. Bodies name
   each input `input:<role>` (`reference_1`…, `end_frame`), and the request hash covers each role's SHA-256.
   `submit()` uploads the files and swaps in their URLs.
   - Pros: the same pattern as the keyframe; switching models stays a `models.yaml` edit; a changed or
     reordered reference is a new request; nothing is uploaded unless the budget is reserved.
   - Cons: each reference is uploaded again for every request that uses it.
2. **Cache upload URLs across requests,** so a style frame used in every shot goes up once per production.
   - Pros: fewer uploads.
   - Cons: an upload URL's lifetime isn't documented. A URL that expires mid-production would fail later
     requests in ways that are hard to see. Uploads are free and small, so there's little to gain.
3. **Add Cinema Studio 4.0 for the video shoot-out.**
   - Cons: it can't start from our keyframe, and its 720p ceiling fails gate 8's 1080 lines (ADR 0027). It
     would need its own path through the visuals stage.

## Decision

Option 1. Each request uploads each distinct file once (a reference used twice, or an end frame equal to the
keyframe, goes up once); uploads aren't reused across requests. Cinema Studio is left out.

`models.yaml` adds three entries **beside** the defaults, which nothing uses yet; named looks (#139) will choose
them:

- `higgsfield_image_references`: Kling Image 4.0 edit, $0.063, up to 10 references;
- `higgsfield_image_references_seedream`: Seedream 5.0 Pro edit, $0.108;
- `higgsfield_video_seedance`: Seedance 2.5 at 1080p, high bitrate, audio off, $0.6518 a second.

`limits.max_images`, which already caps the critic's images, caps the references. A format that takes no
references (`soul`, `kling_image`) or no end frame (`kling_sound`) refuses them with `UnusableInputError` before
anything is reserved. The dry run lists such a request as a problem.

## Consequences

- Good:
  - Stills can follow a style frame and a character sheet, and clips can end on a chosen frame. These are the
    two tools the illustrated looks need.
  - End frames cost nothing extra on the shipped Kling 4.0 model.
  - The bodies, the prices and the refusals are tested offline. The live smoke test asks `/estimate` about
    every new shape before spending, and pays about $0.63 for one reference-image still and one end-frame
    clip.
- Bad / accepted costs:
  - **Seedance is expensive.** A 30-second film of six ~5 s shots (6 s clips) costs about $23 in clips on
    Seedance, against about $7 on Kling 4.0. The style test (#140) has $100 in all, so Seedance can't make all
    four films. The live smoke checks its price for free but doesn't pay for a Seedance clip ($2.61 for 4 s).
  - The reference-image models need the prompt to name the references (`@image_1`…). That is the storyboard's
    job (#139), not the adapter's.
  - A WebP reference passes our check, but Kling Image edit documents only JPG and PNG. Higgsfield would refuse
    it at submit, uncharged. Today every reference and keyframe we make is a PNG.
- Revisit when:
  - Higgsfield documents how long an upload's URL lasts, and uploads become a cost or a delay worth caching;
  - Cinema Studio gains a start frame or 1080p;
  - Seedance's 1080p price falls near Kling's.
