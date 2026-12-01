# 0027. Visuals on Kling Image 4.0 and Kling 4.0 at 1080p, each Higgsfield model with its own request body

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #131

## Context

The first live film (#30, `earth-rings-live`) used Soul V2 keyframes and Kling 3.0 standard clips at 720p.
About half its shots didn't show what was narrated, and the clips looked soft. The user judged its visuals poor
and chose new models on 2026-12-01: **Nano Banana Pro** for keyframes and **Kling 4.0 image-to-video at 1080p,
sound off** for clips.

Nano Banana Pro isn't available through Higgsfield's API. It's missing from the API docs' image catalog, from
the API console's image catalog, sitemap and pricing page, and from the OpenAPI file. Its likely model URLs all
return 404. Higgsfield sells it only in its consumer web app, for credits. The user then chose **Kling Image 4.0**
text-to-image at 2k instead. Kling 4.0 image-to-video is in the API.

Both models are documented on their API console pages rather than in docs.higgsfield.ai (read 2026-12-01):

- Kling Image 4.0 (`kling-image/v4.0/text-to-image`,
  [page](https://open.higgsfield.ai/models/kling-image/v4.0/text-to-image)) takes `prompt` (up to 50,000
  characters), `resolution` (`2k`, `4k`, `8k`) and `aspect_ratio` (16:9 among others), and nothing else. It has no
  seed field. A still costs $0.063 at 2k, $0.094 at 4k and $0.157 at 8k. The pixel size of a 2k still isn't
  documented.
- Kling 4.0 image-to-video (`kling-video/v4.0/image-to-video`,
  [page](https://open.higgsfield.ai/models/kling-video/v4.0/image-to-video)) takes `image_url`, an optional
  `prompt` (no documented limit), `duration` (whole seconds, 3–30, default 10), `resolution` (`720p`, `1080p`,
  default 1080p) and `dynamic_range` (`sdr`, `hdr`). It has no `sound`, `seed`, `cfg_scale` or `aspect_ratio`
  field: the clip takes the shape of its first frame. It costs $0.1879 a second at 1080p SDR ($0.1257 at 720p,
  $0.2349 at 1080p HDR). The response follows the same submit-and-poll lifecycle as before.

The adapters built one body each, Soul's and Kling 3.0's. These new models take different bodies, and the issue
asks that switching back stay a `models.yaml` edit. Python files may not name a vendor model id (red line 8, and
`tests/test_no_vendor_model_ids.py`), so the code can't choose a body by matching the id.

## Options considered

1. **A `request_format` on the registry entry.** `ModelSpec` gains an optional snake_case `request_format`.
   The Higgsfield adapters build the body it names (`providers/higgsfield/bodies.py`) and refuse any other:
   `soul` and `kling_image` for stills, `kling_sound` (Kling 3.0's shape) and `kling_resolution` (Kling 4.0's)
   for clips.
   - Pros: the id and its body live side by side in `models.yaml`, so switching models is one edit there. An
     unknown or missing format fails before anything is reserved.
   - Cons: a registry field that only one vendor uses so far.
2. **Pick the body by matching the model id in code.**
   - Cons: puts vendor ids in Python, which red line 8 forbids.
3. **One adapter class per model**, chosen in the factory.
   - Cons: four classes sharing one job flow, and the factory would still need to know which model a key
     names.

## Decision

Option 1. `models.yaml` ships:

- `higgsfield_image`: Kling Image 4.0, `request_format: kling_image`, $0.063 a still, `max_chars` 50,000.
- `higgsfield_video`: Kling 4.0 image-to-video, `request_format: kling_resolution`, $0.1879 a second,
  3–30 s, no `max_chars`.

Both are priced at their list price (2026-12-01), so the estimate doesn't undercount (ADR 0016). Comments next
to the entries give the earlier models' values, for switching back.

How the bodies work:

- **Stills** always ask for `2k`, the size the price is for. A request with a long edge over 2,048 pixels is
  refused. The visuals stage still asks for 1920×1080 and accepts whatever larger 16:9 still comes back. The
  adapter reports the size FFprobe read, and gate 8 checks the clip, not the still.
- **Retakes without a seed.** The visuals stage retries a shot with the attempt number as the keyframe's seed.
  Kling Image has no seed field and refuses unknown fields. So, for `kling_image`, the seed isn't sent: it goes
  into the request hash as `take`. A retake is then a new request, a fresh sample from a model that doesn't
  repeat itself, rather than a cache hit on the rejected still. `ShotVisual.keyframe_seed` records the take
  number. Soul still sends the seed, and its request hashes are unchanged.
- **Clips** pin `resolution: "1080p"` and `dynamic_range: "sdr"` rather than relying on defaults, so a changed
  default can't change what a cached request means. The endpoint has no sound switch. The FFmpeg editor takes
  only each clip's picture (`[n:v]`), and a test pins that, so any audio track Kling returns is ignored.
- **Gate 8** now requires 1080p clips (`gates.yaml` `min_height: 1080`). A switch back to a 720p model must
  lower it too.
- **Recorded replays.** The live recordings were made on Soul and Kling 3.0. Their offline replays
  (`tests/providers/higgsfield/test_recorded.py` and the doctor's `test_recorded_auth.py`) read each recorded
  model id from the cassette and work out its body format from the recorded body. They keep replaying until
  `make smoke-live` records again on the shipped models.

## Consequences

- Good:
  - visuals on the models the user chose, with 1080p clips that need no upscaling in the edit
  - switching models stays a `models.yaml` edit, for any model whose body format exists
  - offline tests and the dry run price the new models from the registry, with no network
- Bad / accepted costs:
  - **Cost.** Clips cost about $0.19 a second instead of $0.07, and stills $0.063 instead of $0.006.
    - A 30-second film of 6 shots of about 5 s asks for 6 s clips (the 0.5 s crossfade handle, rounded up to
      whole seconds). That's 36 s × $0.1879 = $6.76 of clips plus 6 × $0.063 = $0.38 of stills, about **$7.14**
      before any retake.
    - On the earlier models, the same film cost about $2.61.
    - Without handles, 30 s of clip and 6 stills would be $6.01.
  - **Live smoke test.** It now costs $0.63 (a still and the shortest 3 s clip). That's over the usual $0.50 per
    adapter, so its cap is $0.70. `make smoke-live` keeps its $2 cap for the whole run.
  - **Undocumented details.** The pixel size of a 2k still isn't documented, and neither is the wording of
    `/estimate` for Kling 4.0. The live test reads the old models' rate descriptions, so its first run on Kling
    4.0 may need its parser adjusted.
  - **Retakes.** A seedless retake can't be reproduced exactly. The same take number hits the cache, but a cleared
    cache makes a different still.
- Revisit when:
  - the user judges a 30-second film's keyframes or clips (#131)
  - Nano Banana Pro appears in Higgsfield's API
  - a bill or `/estimate` disagrees with these prices
  - keyframe QC (#124) needs the still's exact size
