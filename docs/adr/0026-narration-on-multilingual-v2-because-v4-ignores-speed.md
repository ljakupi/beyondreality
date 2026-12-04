# 0026. Narration runs on Eleven Multilingual v2, because Eleven v4 ignores voice speed

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #121

## Context

The narration stage (#25) fits each take to the storyboard's length. When a take is more than 5% off, it is
spoken again with `voice_settings.speed` scaled by how far off it was, within 0.7–1.2. `models.yaml` named
`eleven_v4`, ElevenLabs' newest model.

The first live M3 run (#30, `earth-rings-live`) showed the problem:
- The first take ran 74.32 s against a storyboard of 89.6 s.
- The retry asked for speed 0.829 and came back at 74.4 s, so the gate failed for good.

ElevenLabs' docs say speed control isn't available on Eleven v3 or v4. Multilingual v2 and Flash v2.5 apply it.
The API accepts the field on v4 and ignores it, so nothing failed. The dry run (ADR 0025) couldn't see it
either, because the fakes honour any speed.

## Options considered

1. **Switch narration to Eleven Multilingual v2.**
   - Pros: the stage's retiming works as designed. The price matches v4 on the API pricing page ($0.08 per
     1,000 characters). It's a one-line change in `models.yaml`.
   - Cons: an older model than v4, so the voice quality may differ.
2. **Keep v4 and fit the picture to the narration.** Drop speed retiming, widen the gate to the target length,
   and scale the storyboard's shots to the real narration.
   - Pros: keeps v4.
   - Cons: a redesign of the narration stage and its gate.
3. **Keep v4 and calibrate the brand bible's pacing to the voice.**
   - Pros: cheapest.
   - Cons: any script that lands more than 5% off still fails, with no way to recover.

## Decision

Option 1 (the user chose it on 2026-12-01).
- `elevenlabs_tts` is `eleven_multilingual_v2`.
- `Limits` gains `min_speed` and `max_speed`, which must be set together. A speech model without them is one
  that ignores speed.
- `ElevenLabsSpeech` refuses a speed other than 1.0 on such a model, and a speed outside the range on any model,
  with `UnusableInputError`, before anything is reserved. Its `estimate_cost` does the same, so the dry run
  lists the refusal as a problem and a live run stops before spending.

## Consequences

- Good:
  - The retime retry works on a live run.
  - A speech model that ignores speed can no longer fail silently. The registry says which speeds it applies,
    and a dry run catches a mismatch.
- Bad / accepted costs:
  - Narration is on an older model than v4.
  - The recorded live speech cassette was made on v4. Its offline replay uses the model it was recorded with
    until `make smoke-live` re-records it.
  - This voice reads about 17% faster than the script's pacing assumes, so retimes near 0.83 will be common.
    That's within range, but calibrating the pacing is still worth doing.
- Revisit when: ElevenLabs adds speed control to v4 or a newer model, or the narration stage switches to fitting
  the picture to the voice (option 2).
