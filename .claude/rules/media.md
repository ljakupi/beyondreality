---
paths:
  - "brstudio/editors/**"
  - "brstudio/media/**"
---
# Editors and media

- Editors implement `EditorAdapter` (`name`, `capabilities()`, `build(plan, workdir)`, `render(build, export)`). They read only the `EditPlan` and asset files, never stage internals or the database.
- FFmpeg filtergraphs are built as data (a small builder that renders the graph string) so they can be unit-tested without running FFmpeg. Snapshot-test the generated graph for fixture plans.
- Invoke FFmpeg/FFprobe with argument lists and `-nostdin -hide_banner -y`, and capture stderr for error messages. Parse FFprobe output with `-of json`.
- Master spec: 1920×1080, 24 fps (the clip models' rate, ADR 0028), H.264 (try `h264_videotoolbox`, fall back to `libx264`), AAC 48 kHz, integrated loudness from `brand_bible.yaml` (default −14 LUFS) measured with two-pass `loudnorm`. Shorts: 1080×1920 at 30 fps.
- Every render is validated with FFprobe (resolution, fps, duration, streams) before it is reported as done.
- Premiere and other fragile integrations run on a project *copy*, behind the adapter, and fall back to FFmpeg on any failure.
- Write outputs to a temporary path and rename them atomically into `library/NNNN-<slug>/renders/` once validated.
