# 0028. The master is rendered at 24 fps, the clip models' own rate

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #133

## Context

The implementation plan set the master to 1920×1080 at 30 fps, and media prep converted every clip to 30 fps.
The clip models generate 24 fps footage: Kling 3.0 and Kling 4.0 both deliver 1916×1080 at 24 fps (ADR 0027).
Converting 24 fps to 30 repeats every fourth frame. In the 30-second live film (`earth-rings-30s`), pans juddered
and the user called the motion "robotic". The master was also re-encoded at 12 Mbps from 15–21 Mbps clips, which
softened them.

## Options considered

1. **Keep 30 fps and interpolate frames** (motion-compensated `minterpolate`).
   - Pros: matches the old spec.
   - Cons: it invents frames, with warping artefacts on fine detail, and slows renders a lot.
2. **Render the master at the clips' 24 fps.**
   - Pros: every source frame shows once, with no judder and no invented frames. 24 fps is the documentary and
     cinema norm, and YouTube plays it as is.
   - Cons: departs from the plan's 30 fps.
3. **Choose the rate per film from its clips.**
   - Pros: always matches the source.
   - Cons: more moving parts than one fixed rate, while today every clip model is 24 fps.

## Decision

Option 2.
- `MASTER_FPS` is 24 in `brstudio/stages/edit_compile.py`.
- Clips at other rates are still conformed to the master's rate.
- The VideoToolbox bitrate goes from 12 to 24 Mbps, and libx264 from CRF 18 to CRF 16.

## Consequences

- Good: pans are smooth again. The master keeps the clips' sharpness.
- Bad / accepted costs:
  - The fakes make 30 fps clips, so offline runs convert 30 to 24 fps. That's fine for tests.
  - Masters are about twice the size.
  - Shorts are still specified at 30 fps and need the same decision when they arrive (M10).
- Revisit when: a clip model delivers 25, 30 or 60 fps footage, or shorts need their own rate.
