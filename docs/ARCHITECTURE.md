# Architecture

This is the living architecture of Beyond Reality Studio. It started as the architecture sections of
`IMPLEMENTATION_PLAN.md` (29 Nov 2026). From now on **this file is the source of truth**: when the code
diverges from it on purpose, update this file in the same PR and record the reason as an ADR in `docs/adr/`.

## Invariants

These hold for every change. `CLAUDE.md` lists them as red lines, and the reviewer agent checks them.

1. **Contracts first.** Stages exchange typed, versioned Pydantic artifacts (`brstudio/contracts/`) exported to
   JSON Schema (`schemas/`). Nothing passes untyped dicts between stages.
2. **All provider traffic goes through `brstudio/providers/`**, which caches by `request_hash`, records every
   call in `provider_calls`, and refuses calls that would exceed the production budget.
3. **Automated gates.** Each stage ends in a machine-checked gate with a retry budget, a fallback, then
   escalation. Only *Publish* (L0) requires a human.
4. **Separation of generation and judgement.** The model that grades an output never produced it.
5. **Deterministic edit plan.** `edit_plan.json` is compiled by code, never written by an LLM.
6. **Editors behind an adapter.** FFmpeg is always available. Premiere and others are optional upgrades.
7. **Local-first and resumable.** State is in Postgres, media is on disk with SHA-256 hashes, and any run can be
   killed and resumed without paying twice.

## Dependency rules

```text
cli ──▶ orchestrator ──▶ stages ─────────────▶ providers ──▶ (vendor APIs)
              │  │            ├──▶ media, editors     ▲
              │  │            └──▶ contracts ◀── (everything may import contracts)
              │  └──▶ store ──────────────────────────┘
              └──▶ db            review, publish, analytics ──▶ db, providers, contracts
```

- `contracts` imports nothing from `brstudio`.
- `providers`, `media` and `editors` never import `stages` or `orchestrator`.
- `store` (production folders, artifact and asset records) sits below `orchestrator` and above `providers`: it
  may import `providers` (for `GeneratedMedia` and `LicenceRecorder`), and `providers`, `media` and `editors`
  never import it
  ([ADR 0018](adr/0018-production-records-folder-number-versioned-artifacts-store-layer.md)).
- Only `cli` (and the review app's entry point) wires concrete implementations together.
- Read-only reporting commands (such as `br cost`) may read `db` and the cost ledger directly; anything that runs
  stages or spends money goes through the orchestrator.
- Any layer except `contracts` may import `config` and `logging`. `config` imports nothing above `logging` and `errors`.
- `media` holds deterministic measurements our own code takes of files (`media/audio.py`: `peak_dbfs`;
  `media/video.py`: `probe_clip`, FFprobe's size, frame rate and length, and `probe_render`, a render's picture and
  sound; `media/loudness.py`: `measure_loudness`,
  FFmpeg's EBU R128 integrated loudness and true peak; `media/image.py`: `image_suffix`). `media/tools.py` runs
  FFmpeg and FFprobe for them. It sits in the layer with `providers` and `editors`, and imports neither.
- `doctor/base.py` (the check registry) imports nothing from `brstudio`, so any layer can contribute a check.
  The checks themselves may read `config`, `db` and `media`.
- Nothing imports `cli`.
- `stages` never import `db` or `store` directly: stages make artifacts and the orchestrator persists them.

`make check` enforces these rules with import-linter (`lint-imports`), including indirect imports (except the
stages → `db`/`store` rule, which checks direct imports: a stage's providers reach `db` through the ledger). The rules are in
`pyproject.toml` under `[tool.importlinter]`. Wildcards (`brstudio.*`) cover packages added later, and the layer
rule's `stages`, `orchestrator`, `media` and `editors` are optional until those packages exist. `logging`, `errors`,
`hashing` and `files` (atomic writes) import nothing from `brstudio`. Change the rules there
and in this section together.

## Configuration and logging

- **Settings** (`brstudio/config/settings.py`) are one frozen pydantic-settings object. It reads `BR_*` environment
  variables first, then `.env` in the working directory, then defaults. `.env.example` documents every setting.
  - It's the only module allowed to read the environment; a ruff `banned-api` rule enforces that.
  - An invalid value or an unknown `BR_*` name raises `SettingsError`, which the CLI turns into exit 2.
  - `br config show` prints the effective values, with any URL password masked.
  - Secrets are never settings: they come from the Keychain.
- **Secrets** (`brstudio/config/secrets.py`) are the API keys named by `SecretName`, stored under the Keychain
  service `brstudio` through `keyring`.
  - `SecretStore` takes its keyring backend as a parameter. Callers use `SecretStore.from_keychain()`, which picks
    keyring's active backend, so `secrets.py` is the only module that imports `keyring`. Tests install an in-memory
    backend for every test and fail if any other backend is active before or after a test.
  - Values come back as `Secret`, which renders as `***` in `str`, `repr`, f-strings and logs, and can't be pickled
    (so it never reaches the provider cache). Call `reveal()` only where a provider sends the key.
  - `require()` raises `MissingSecretError`, which names the `br secrets set <name>` command that fixes it.
  - `br secrets set <name>` prompts without echoing, and `br secrets status` prints present or missing only.
- **The CLI**'s root callback only records the global flags. A command's first `_settings(ctx)` call loads settings
  and configures logging, so `--help` works even when the config is broken. Commands pass settings down as parameters,
  and nothing below the CLI loads them again.
- **Logs** are structlog events written to **stderr**, so stdout stays clean for command output.
  - On a terminal they render for people; anywhere else, as JSON lines.
  - `--log-json` forces JSON and `-v` forces DEBUG.
  - Logged tracebacks (and `br`'s crash output) never show local variables, which could hold a revealed API key.
  - Records from stdlib loggers (httpx, SQLAlchemy, Alembic) go through the same renderer and level, with a `logger`
    key.
  - `log_context(production_id=, stage=, attempt=)` binds those keys to every line written inside it, through context
    variables, so they follow async tasks.

## Environment check (`br doctor`)

`brstudio/doctor/` answers one question: can this machine run the pipeline?

- `base.py` defines the `Check` protocol (`name` and `async run() -> CheckResult`), an ordered `CheckRegistry` and
  `run_checks()`.
  - A result is `ok`, `warn`, `fail` or `skip` (not checked, and why), with a detail and a hint that says how
    to fix it.
  - A check that crashes becomes a `fail` row, so one broken check never hides the rest of the report.
  - A 10 s timeout also turns a check into a `fail` row, but it only covers work the check awaits (the database,
    subprocesses, and the network auth checks). The Keychain, file and disk checks are quick synchronous calls that
    a timeout can't interrupt.
- `builtin_checks(settings, store)` registers the default checks:
  - Python 3.12+
  - `ffmpeg` and `ffprobe` on `PATH`, with their versions
  - an H.264 encoder (`h264_videotoolbox` or `libx264`)
  - Postgres reachable, with the URL password masked
  - the schema at Alembic's head
  - each API key (missing is a `warn`)
  - a writable `BR_LIBRARY_ROOT`
  - free disk (below `BR_MIN_FREE_DISK_GB` is a `warn`)
- Then an auth check per vendor (`<vendor> auth`, #21), each one free request with the stored key. They live in
  `providers/<vendor>/auth.py` (`AuthCheck` in `providers/auth.py`, assembled by `providers/auth_checks.py`)
  and skip the call pipeline: nothing is generated, so nothing is reserved, recorded or cached
  ([ADR 0017](adr/0017-doctor-auth-outside-the-pipeline-and-smoke-runs-in-the-dev-ledger.md)). Each request
  has a 3 s timeout per phase and one retry, and each check an 8 s deadline (a `warn` when missed, so a silent
  network never becomes the doctor's 10 s `fail`). Answers are reported without their bodies.
  - A `models.yaml` row comes first: `ok` with the model count, or `fail` with each problem, in which case the
    auth rows are `skip` instead of crashing the doctor.
  - OpenAI and Anthropic: `GET /models/{id}` for each of their models in `models.yaml`. A 404 fails, naming
    the model.
  - ElevenLabs: `GET /user` shows plan usage. A key without the User permission still passes, since its
    `missing_permissions` answer proves it's valid. Then one request per permission the adapters use, each
    built to fail validation: an unknown voice (Text to Speech), a non-audio file (Forced Alignment), and a
    length below the minimum (Music, Sound Effects). `missing_permissions` or `insufficient_permissions` fails,
    naming the permission. A probe that is *accepted* (2xx) is a `warn`: it may have generated audio and been
    charged, and the probes need revisiting (ADR 0017). Only the text-to-speech probe is known to hit the permission check first; for the
    others that's inferred.
    - Observed with a fully permitted key (2026-12-01): text to speech 404 `voice_not_found`, alignment 400
      `invalid_audio`, sound effects 400 `invalid_generation_settings` (handler checks), music 422 (schema
      validation). The music probe therefore proves the permission only if ElevenLabs checks permissions before
      parsing the body.
    - A key without the User permission answers `GET /user` with 401, `status: missing_permissions`, inside the
      newer `type`/`code` envelope.
  - Higgsfield: the free `/estimate` for a 1280x720 still on `higgsfield_image`, in its own body format. A 403
    means a disabled or expired key, or an empty balance.
  - A refused key (401/403) fails with the command that replaces it. No answer, a 429 or a 5xx is a `warn`.
    Offline, or without a key, the row is `skip` (the key row already warns).
- `br doctor` prints a table, or `--json`. It exits 1 only when a check fails.

## Contracts

`brstudio/contracts/` holds the artifacts that stages exchange. It imports nothing from `brstudio`.

- `base.py`: `Artifact`, the Pydantic base every contract extends. It's frozen and rejects unknown fields
  (ADR 0008).
  - Each subclass sets `kind` (such as `gate_result`) and `schema_version: Literal["<major>.<minor>"]`.
  - `schema_version` has **no default**. Every file and every LLM output states its version, so a file from an older
    version can never be read as the current one. OpenAI's strict structured outputs need every field required anyway.
    The one exception is deliberate: `contracts/upgrades.py` maps a saved file of an older minor version to the
    current one, where the new field can be given safely, as the store reads it (`ArtifactStore.load`). Today that's
    only storyboard 2.0 to 2.1, with no visual notes (ADR 0034).
    The cost is that code building an artifact passes `schema_version="1.0"`.
  - Validation is **strict**: no `"true"` → `True` or `"0.5"` → `0.5` coercion. A model then accepts exactly what its
    exported schema accepts. JSON input still takes whole numbers for floats and arrays for tuples. Parse files and LLM
    output with `model_validate_json`; Python callers pass tuples for array fields.
  - Containers are read-only too: tuples for arrays, and the `FrozenMapping[K, V]` field type for mappings such as
    `GateResult.scores`. It stores a `FrozenMap` and exports the plain mapping schema. An artifact can't change after
    validation, yet it still hashes, deep-copies and pickles.
  - Nested parts extend `ContractModel`, which has the same strict, closed and frozen config. `SnakeName` and
    `NonBlank` are the shared text types, and `validation_problems()` turns a `ValidationError` into `where: what`
    lines.
  - `ItemId` is the id of an item that other items or artifacts refer to (`c1`, `ch2-l3`): lowercase letters, digits,
    `_` and `-`, up to 64 characters. `duplicates()` finds repeated ids for the unique-id validators.
- The text artifacts (#10). Each checks only its own consistency. Checks between artifacts (a script's claim ids exist
  in the dossier, banned words, title length, YouTube's chapter rules, thumbnail colours in the brand palette) belong
  to the gates.
  - `research.py`: `Dossier` 1.0 (stage 2) holds `topic`, then `sources` and `claims`, with at least one of each.
    - A `Source` has an `id`, an http(s) `url`, its registrable `domain` (the URL's host must be on it), a `tier`, a
      `title`, an aware `retrieved_at` and the verbatim `excerpt` the fact-check reads.
    - `SourceTier` is `primary` (journals, agencies, official records), `secondary` (established press, reference
      works) or `tertiary` (anything else). Which tiers count is gate 2's decision (#39).
    - A `Claim` has an `id`, `text`, at least one `source_ids` and a `key` flag.
    - Source ids, claim ids and URLs are unique, and every cited source exists.
    - The exported schema gives `url` an http(s) pattern in place of Pydantic's `format: uri`, which also admits
      `ftp:` and `mailto:` and which not every structured-output API supports.
    - The contract checks that the URL is on `domain`, not that `domain` is the registrable one. Gate 2 works out
      independence from the URL itself (#39).
  - `script.py`: `Script` 1.0 (stage 3) holds a `title`, the `hook` lines, then `chapters` (each an `id`, a `title`
    and lines).
    - A `Line` has an `id` that stays stable across rewrites (storyboard shots refer to it), `text`, `claim_ids` and
      a positive `estimated_s`.
    - `claim_ids` may be empty, because not every line states a fact, and the M3 script has no dossier yet.
    - Line and chapter ids are unique, and a line cites each claim once.
    - The read-only properties `lines`, `estimated_s` and `claim_ids` serve the gates. They aren't in the schema.
  - `fact_check.py`: `FactCheckReport` 1.0 (stage 4) holds one `ClaimCheck` per claim: `claim_id`, a `verdict`
    (`supported`, `contested` or `removed`), a `rationale` and a `confidence` from 0 to 1. `contested` lists the
    claims gate 4 must clear from the narration.
  - `packaging.py`: `Packaging` 1.0 (stage 5) holds exactly 10 distinct `titles`, a `description`, distinct `tags`,
    and `chapters` that start at 0 s and only move forward.
    - It also holds exactly 3 `thumbnail_concepts` with distinct ideas, each an `idea`, an `overlay_text` (or null)
      and the brand `palette` roles it uses.
    - Titles, tags and thumbnail ideas count as the same when they differ only in case or spacing.
- The media artifacts (#11). As with the text artifacts, each checks only itself. These checks belong to the gates:
  provider clip limits (#24), the 10% hero cap (#45), narration within ±5% of the storyboard (#25), shot line ids
  that exist in the script, and assets that exist with matching hashes (#28).
  - Shared types in `base.py`:
    - `Seconds` (finite, > 0) and `Timestamp` (finite, ≥ 0)
    - `Sha256` (64 lowercase hex characters)
    - `Slug` (lowercase words joined by single hyphens, at most 120 characters, like the `productions.slug`
      column)
    - `RelativePath`, which uses the same safe-segment rule as the brand bible's paths
    - `TIME_TOLERANCE_S` (1 µs), the slack allowed when a computed end (start + duration) is compared with a start
  - `storyboard.py`: `Storyboard` 2.1 (stage 6, [ADR 0029](adr/0029-storyboard-2-0-directs-motion-and-one-film-style.md); 2.1 adds `visual_notes`, [ADR 0034](adr/0034-no-topic-specific-instructions-and-per-film-visual-notes.md))
    holds the film's `style` (the look's style line, added to every keyframe prompt) and `scenes`, each made of
    `shots`.
    - A `Shot` has an `id`, its `line_ids` (at least 1), `duration_s`, `prompt` (the keyframe), `negative_prompt`
      (what must not appear, or null; added to the keyframe and clip prompts), a `camera_move` (a `CameraMove`
      enum), `atmosphere`, `motion` (what moves in the clip and what stays still) and a `tier` (`ShotTier`: hero,
      motion, still).
    - Scene and shot ids are unique.
    - Reading every shot's `line_ids` in screen order, a line repeats only while it's still being heard: narration
      is heard once and in order, so nothing returns to a line once the next one has started, within a shot or
      across shots. A line may span several shots, across a scene boundary.
    - The read-only properties are `shots` and `duration_s`.
  - `alignment.py`: `Alignment` 1.0 (stage 7) covers one narration audio file: its `duration_s` and its `words`.
    - Each word has `text`, `start_s`, `end_s` and the `line_id` it belongs to. The narration stage assigns line ids
      once, so retiming (#25), captions (#49) and the transcript diff (#54) don't have to match text again.
    - Words run in order without overlapping, and the last one ends within the audio (give or take
      `TIME_TOLERANCE_S`, since the audio's duration is measured separately). A line's words are consecutive.
    - Provider adapters tidy raw alignments to meet these rules.
    - `line_spans` maps each line to its (start, end).
  - `narration.py`: `Narration` 1.1 (stage 7) holds the `voice_id`, the `tracks` and the fitted `shots`.
    - A track is one spoken part (`hook`, or a chapter id): its `audio` (a `FileRef`, path and SHA-256), `at_s`,
      `peak_dbfs`, the take's `speed` and `seed`, the aligner's `alignment_loss`, and its own `Alignment` (word
      times from the track's start). Its length is its alignment's `duration_s`.
    - Tracks run back to back from 0 s, and each script line is spoken in one track only.
    - `shots` (id, `at_s`, `duration_s`) are the storyboard's shots retimed to the audio: back to back from 0 s
      to the narration's end. The storyboard stays the plan
      ([ADR 0020](adr/0020-stages-hand-media-to-the-runner-and-narration-holds-fitted-shots.md)).
    - `combined_alignment()` puts every word on the narration's one timeline, for captions.
    - 1.1 adds `alignment_file` (a nullable `FileRef`) to each track and to the narration: the track's
      `Alignment`, and the combined one, as JSON files of their own, which the edit plan names
      ([ADR 0023](adr/0023-narration-writes-alignment-files-handed-to-the-runner.md)). A 1.0 narration no
      longer loads, so its production needs a new slug.
    - `FileRef` lives in `contracts/base.py`, shared with the edit plan.
  - `keyframes.py`: `Keyframes` 1.0 (stage 7a, [ADR 0032](adr/0032-named-looks-a-keyframes-stage-and-stop-after.md))
    holds the `look` the stills were made in and one entry per storyboard shot, in screen order: its `keyframe`
    (`FileRef`) and `seed`. Shot ids are unique. It's saved as `images/keyframes.v<N>.json`.
  - `visuals.py`: `Visuals` 1.0 (stage 8) holds one entry per fitted shot, in screen order: the `keyframe` and
    `clip` (`FileRef`s), the `keyframe_seed`, the clip length asked for (`requested_s`), and the clip's `spec`
    (`resolution`, `fps`, `duration_s`) as FFprobe read it. Shot ids are unique.
  - `music.py`: `Music` 1.0 (stage 9) holds the `beds` in timeline order, without overlaps. Each bed has its `audio`
    (`FileRef`), `at_s`, `duration_s` (the file's), the length asked for (`requested_s`), the `prompt`, its
    `loudness` (`integrated_lufs`, `true_peak_dbtp`, floored at -70) and its `licence`: the provider terms it was
    made under (provider, URL, version, `commercial_ok`), null only for a fake's media. `SoundPlan` (cues without
    files) stays for the SFX planning that arrives with long-form.
  - `asset.py`: `AssetRef` 1.0 records one media file. It holds `media` (a `MediaKind`: image, video or audio; it
    isn't called `kind`, because `kind` is the artifact's registry key), a library-relative `path`, `sha256`,
    `duration_s`, `resolution` {width, height}, `fps`, `provider` and `model`.
    - Each kind of media sets exactly its own fields: an image has a resolution, a video has a duration, a
      resolution and an fps, and audio has a duration. The other fields are null.
    - `provider` and `model` are both null for files our own code makes.
  - `sound.py`: `SoundPlan` 1.0 (stage 9) holds the production's `music` cues (at least 1) and `sfx` cues.
    - A `MusicCue` has an `id`, `at_s`, `duration_s` and a `prompt`. An `SfxCue` has an `id`, `shot_id`, `offset_s`,
      `duration_s` and a `prompt`.
    - Cue ids are unique across both lists, and music beds run in order without overlapping.
    - It's one artifact rather than one per cue, so a production has a single sound plan.
  - `qc.py`: `QCReport` 1.0 (stage 12) holds `master_sha256` (the render that was checked), `checks` (a snake_case
    `name`, `passed` and `details`), `flagged_shot_ids` and `ai_disclosure`.
    - Check names and flagged ids are unique, and flagged shots need at least one failed check.
    - `failed` lists the failed checks. `passed` is true only when none failed and the disclosure is set.
- `render.py`: `Render` 1.0 (stage 11, #29) records one rendered export.
  - It holds the `export` name, the `editor` and `encoder` that made it, the `file` (path and SHA-256) and its
    `spec` as FFprobe read it: resolution, fps, the file's length and each track's (the file lasts as long as its
    longest track), video and audio codec, sample rate.
  - The file must sit directly in `renders/`. Codec and container are the editor's choice, so they're recorded here
    rather than in the plan.
- `edit_plan.py`: `EditPlan` 1.0 (stage 10, #12) is the timeline every editor renders.
  - It's compiled by code, never written by an LLM (red line 7). The example is under
    [Edit plan contract](#edit-plan-contract-and-editing-adapters).
  - It holds `production` (slug, title, fps, resolution), `brand` (LUT, loudness), `tracks`, `captions`,
    `chapters` and `exports`. The tracks are `v1` for picture, `a1_narration`, `a2_music`, `a3_sfx` and `t1_titles`.
    Every file carries its SHA-256, so gate 10 can check that it still matches. Media paths are relative to the
    production's library folder, and the LUT path is relative to the repository root.
  - Picture: `v1` starts at 0 s and is contiguous. Each clip starts where the last ends (give or take
    `TIME_TOLERANCE_S`), so a gap or an overlap is an error, and each clip's `out_s` comes after its `in_s`. The film
    lasts until the last clip ends (`duration_s`).
  - Transitions sit on the cut and don't move clips ([ADR 0009](adr/0009-edit-plan-transitions-on-the-cut.md)).
    - A transition must be shorter than both neighbouring clips, and the last clip can't crossfade.
    - A crossfade is centred on the cut and shows half its length of each clip's source beyond it, so the incoming
      clip's `in_s` is at least half the crossfade.
    - The FFmpeg adapter (#29) extends clips into those handles for `xfade` instead of shortening the film.
  - Everything else ends within the film. Narration, music and titles don't overlap within their own track, but
    sound effects may.
  - Chapters start at 0, move forward, and start before the film ends. Captions are burned in, written as a
    sidecar, or both.
  - Exports: names are unique, and at least one is the full film at 16:9 (the master). A range has both ends, runs
    forward, and ends within the film. A 9:16 or 1:1 export needs a `reframe`, and a 16:9 export has none.
  - It has four invalid fixtures: overlap, gap, negative duration and export range.
- `gate.py`: `GateResult` 1.0, the verdict every gate returns.
  - The fields are `passed`, `scores` (finite numbers keyed by snake_case criterion), `feedback` and `escalate`.
  - A passed gate can't escalate, and a failed gate needs at least one feedback item so the retry has something to
    act on.
- `registry.py`: `ARTIFACTS`, a read-only map from kind to model. A test fails if a contract model isn't in it.
- `schemas.py` renders each model's JSON Schema (draft 2020-12) to `schemas/<kind>.v<major>.json`.
  - A minor bump rewrites the file. A major bump replaces it with `<kind>.v<major+1>.json`, because the registry
    holds one version per kind; older schemas stay in git history.
  - `make schemas` (the hidden `br export-schemas`) rewrites `schemas/` and removes stale schema files. Only files
    named `<kind>.v<major>.json` count, so it never deletes anything else. Never edit those files by hand.
  - A drift test fails, naming `make schemas`, when a model changes without a re-export.
- `br validate <kind> <file>` checks a JSON file against the model, which is the source of truth.
  - It exits 0 when the file is valid, and 1 with one `  - where: what` line per problem when it isn't.
  - An unknown kind or a missing file is a usage error (exit 2). It needs no settings.
- Every kind has a valid sample, `brstudio/contracts/samples/<kind>.json`, which ships in the package for the fake
  providers ([ADR 0011](adr/0011-fake-providers-ship-in-the-package.md)). It also has
  `tests/fixtures/contracts/<kind>.invalid.json`, and may have more invalid ones named `<kind>.invalid.<case>.json`.
  - A test fails if a registered kind lacks either file.
  - `INVALID_BECAUSE` in `tests/contracts/test_fixtures.py` names, per fixture file, every problem it must report.
- How versions change (minor for additive fields, major plus an ADR for breaking ones) is in `.claude/rules/contracts.md`.

## Brand bible

`brand/brand_bible.yaml` holds the channel's identity in one file. Generators follow it and critics grade against it.
Its contract is `BrandBible` 2.1 (`contracts/brand.py`, exported to `schemas/brand_bible.v2.json`). It covers:

- the narrator: a primary and a backup ElevenLabs voice, each with pinned settings
- the look: the grading LUT, the palette, fonts and title styles
- the named `looks` a film can be made in, and the `default_look`
  ([ADR 0032](adr/0032-named-looks-a-keyframes-stage-and-stop-after.md)). Each `FilmLook` has:
  - `style`, the grade or style line added to every keyframe prompt;
  - `lead_in`, the opening words of every keyframe prompt, added in code;
  - `references`, images under `looks/<name>/` that guide every still, named `@image_1`… in the lead-in or style;
  - `motion` (`restrained` or `animated`), which picks the storyboard's motion rules;
  - `image_model` and `video_model`, keys in `models.yaml`;
  - `avoid` (optional, 2.1, #157), what no still in the look may show, added to every still's "Must not appear"
    list after the shot's own.

  The default look is `painterly-matte` (ADR 0033): a matte painting, drawn on Seedream from a subject-free style
  swatch and animated on Kling 4.0. Its wording keeps close shots painted too
  ([ADR 0036](adr/0036-painted-close-shots-wording-look-exclusions-and-no-micro-detail.md)). `cinematic-realism` (ADR 0030) stays for the films made in it. A production
  keeps the look it was started in (`productions.look`).
- pacing: words per minute, the shot length range, and the hook windows (15 s, or 2 s for shorts)
- loudness (−14 LUFS)
- the pillar mix (40/35/25). How far it may drift is a gate-1 threshold, so it belongs in `config/gates.yaml`.
- banned words and claims
- the AI disclosure text

Cross-field rules catch mistakes a reader would miss:
- The backup voice must differ from the primary.
- Title styles may only use fonts and colours that are defined.
- Every pillar must appear, and the shares must add up to 1.
- No banned item may appear twice.
- The default look is one of the looks. A look's references sit in its own folder and aren't repeated, and an
  `@image_N` in its words never points past them.

- `brstudio/brand/bible.py` loads it.
  - The YAML loader rejects duplicate keys. The parsed data then goes through JSON and `model_validate_json`, so the
    contract stays strict (ADR 0008) and YAML lists become arrays.
  - Values that JSON can't hold, such as unquoted dates or `.inf`, are rejected. `schema_version` must be quoted.
  - Paths (the LUT, and font files) are relative to the bible's folder. They can't be absolute or contain `..`.
- `br brand check [PATH]` validates the file, then checks that every file it refers to exists (the looks'
  references included). It also checks each look's models against `models.yaml`: each must be there and make the
  right kind of media. Only a reference-image model (one with `max_images`) takes references: at least one, and
  no more than its cap. The default path is `brand/brand_bible.yaml`, relative to the working directory.
  - It exits 1 with one `  - where: what` line per problem, and 2 if the bible file itself doesn't exist.
  - Placeholder voices (`placeholder-…`) are warnings, so it still exits 0. The voice has to be chosen and its
    commercial terms checked before video #1. A reference that neither the look's lead-in nor its style names is a
    warning too.
- `brand/br_cinematic.cube` is a 2×2×2 identity LUT standing in for the real grade. An integration test runs it
  through FFmpeg's `lut3d` filter.
- `contracts.brand.Pillar` repeats `db.models.enums.Pillar`, because `contracts` can't import `db`. A test keeps them
  equal.

## Components

One local Python process orchestrates everything. Only generation calls leave the laptop, and editors plug in behind `edit_plan.json`.

```mermaid
flowchart LR
    subgraph Cloud["Cloud AI providers"]
        GPT["OpenAI GPT<br/>research, scripts"]
        CL["Claude<br/>critic, editor agent"]
        HF["Higgsfield<br/>images, video clips"]
        EL["ElevenLabs<br/>voice, music, SFX"]
    end
    subgraph Core["brstudio (local Mac)"]
        OR["Orchestrator<br/>16 stages, gates, retries"]
        AD["Provider adapters<br/>cache, cost ledger, budgets"]
        LIB["Asset library<br/>media files on disk"]
        PG[("PostgreSQL<br/>state, lineage, metrics")]
    end
    subgraph Edit["Editing"]
        EP["edit_plan.json<br/>read by each editor"]
        FF["FFmpeg<br/>default renderer"]
        PR["Premiere Pro<br/>XML import or MCP"]
    end
    subgraph Release["Release"]
        RV["Review app<br/>the one human gate"]
        YT["YouTube<br/>private, then public"]
        SH["Shorts platforms<br/>TikTok, Reels"]
    end
    AD <-->|APIs| Cloud
    OR -->|writes| EP
    EP --> FF
    EP --> PR
    FF -->|renders| RV
    PR -->|renders| RV
    RV -->|approved| YT
    RV -->|approved| SH
    YT -->|daily metrics| PG
    SH -->|daily metrics| PG
```

Read it left to right. The orchestrator calls cloud providers through adapters that cache and cost every request, then writes the edit plan. An editor renders it, and the master goes to review. Metrics from published videos flow back into Postgres and shape the next ideas.

## Repository layout

```text
brstudio/
  cli.py            # `br` commands (Typer): run, resume, doctor, review, publish
  config/           # settings, gates.yaml, models.yaml (model registry + prices)
  contracts/        # Pydantic models -> JSON Schemas (dossier, script, storyboard, edit_plan, qc_report)
  orchestrator/     # state machine, stage runner, retry budgets, escalation
  stages/           # one module per stage, each exposing run() and gate()
  providers/        # openai, anthropic, elevenlabs, higgsfield + cache + cost ledger
  editors/          # ffmpeg/, timeline_export/, premiere_mcp/
  media/            # ffprobe checks, loudness, frame sampling, reframing
  publish/          # youtube, tiktok, meta
  analytics/        # metrics pull + backlog re-ranking
  review/           # FastAPI + HTMX review app
  doctor/           # `br doctor`: check registry and environment checks
  brand/            # loads brand/brand_bible.yaml and checks the files it refers to (`br brand check`)
  db/               # SQLAlchemy models, Alembic migrations
  store/            # production folders, ArtifactStore, AssetStore (`br new`, `br status`)
  library.py        # numbered folders, hard links into the cache, safe relative paths
  files.py          # atomic writes (temp file, fsync, rename)
schemas/            # JSON Schemas exported from contracts/ by `make schemas` (never hand-edited)
prompts/            # versioned prompt and rubric templates
brand/              # brand_bible.yaml, LUTs, fonts, title templates, style references
library/            # generated media (git-ignored)
tests/  docs/  .claude/
```

## Technology choices

| Concern | Choice | Why |
| --- | --- | --- |
| Language | Python 3.12 with `uv` | Best FFmpeg, OTIO, data and provider SDK support |
| Orchestration | Own state machine on Postgres | Local-first and resumable, with no Airflow or n8n to run |
| Concurrency | `asyncio` + `httpx` | Most provider calls are submit-then-poll, so many run in parallel cheaply |
| Database | PostgreSQL via Homebrew, SQLAlchemy 2, Alembic | Matches the brief, easy to back up, migrations owned by Claude Code |
| Contracts | Pydantic v2 + exported JSON Schema | One source of truth for LLM structured outputs, the database and the files |
| Media | FFmpeg / FFprobe wrappers, OpenTimelineIO | Deterministic processing, plus timeline export to Premiere |
| Review UI | FastAPI + HTMX, served locally | A small surface with no front-end build |
| Alerts | Email or a chat webhook | Escalations reach you without watching a terminal |

## Data model

Postgres holds state, lineage and money. The filesystem holds media. Every row that points at a file stores its path *and* a SHA-256 hash, so the library can be audited and deduplicated. Migrations use Alembic, and Claude Code writes them along with the models.

How it's built (`brstudio/db/`):

- **Access** is async: SQLAlchemy 2 over psycopg 3 (`db/engine.py`). The CLI creates one engine per process and
  passes a session factory down. Sessions don't expire attributes on commit, because async code can't lazy-load.
- **Conventions** come from `db/models/base.py` ([ADR 0004](adr/0004-database-keys-and-enums.md)):
  - `bigint` identity keys
  - timestamptz `created_at`/`updated_at` with server defaults
  - money as `Numeric(12, 4)`
  - enums as `VARCHAR` plus a named CHECK constraint, mirrored by a `StrEnum`
  - a naming convention for every constraint
- **Migrations** run synchronously in `db/migrations/env.py`, on the same URL. `db/migrate.py` builds an Alembic
  config for any URL, which tests use and `br doctor` will.
- **Tables today:** `ideas`, `productions`, `provider_calls`, `licences`, `artifacts` and `assets`. A production's
  `idea_id` is nullable with `ON DELETE SET NULL`, so a production can start from a command-line topic and outlive its
  idea. The other tables arrive with the issues that need them.
- **Files on rows** (#22): `artifacts` and `assets` store `path`, relative to the production's folder, with its
  `sha256`. A CHECK holds both: the hash is 64 lowercase hex characters, and the path's segments are safe (no `..`,
  hidden or empty segments, never absolute), the same rule as `library.safe_relative_path()`. Both tables
  `CASCADE` with their production. `assets.licence_id` points at `licences` with `ON DELETE RESTRICT`, so terms
  can't disappear while an asset made under them exists. It's null for media without terms (fakes, our own renders).
- **Spending** has one source of truth: the `provider_calls` ledger. A production's spend is the sum of its calls'
  `cost_usd`; there is no `spent_usd` column to drift out of step
  ([ADR 0007](adr/0007-ledger-is-the-only-record-of-spending.md)). A call's `production_id` is nullable with
  `ON DELETE SET NULL`, so calls outside a production (trend scouting, live smoke tests) are recorded too, and the
  money record outlives a deleted production.

| Table | Purpose | Key columns |
| --- | --- | --- |
| `ideas` | Ranked content backlog | `title`, `pillar` (science, future, history), `score`, `signals` jsonb, `status` |
| `productions` | One documentary (or short) in flight | `idea_id`, `slug`, `format`, `target_minutes`, `state`, `budget_usd`, `folder_number` |
| `stage_runs` | Every attempt of every stage | `production_id`, `stage`, `attempt`, `status`, `gate_result` jsonb, `cost_usd`, `error` |
| `artifacts` | Versioned structured outputs (dossier, script, storyboard, edit plan, QC report) | `production_id`, `kind`, `version`, `schema_version`, `path`, `sha256` |
| `claims` | Every factual claim in a script | `text`, `verdict` (supported, contested, removed), `sources` jsonb, `confidence` |
| `shots` | Storyboard units | `scene_ref`, `order`, `duration_s`, `prompt`, `selected_asset_id`, `status` |
| `assets` | Every generated or derived media file | `production_id`, `kind`, `provider`, `model`, `prompt`, `params` jsonb, `path`, `sha256`, `duration_s`, `width`, `height`, `fps`, `qc_score`, `licence_id` |
| `licences` | Provider terms captured at generation time | `provider`, `terms_url`, `terms_version`, `commercial_ok`, `captured_at` |
| `provider_calls` | Cost ledger and idempotency cache | `production_id`, `provider`, `model`, `request_hash`, `status`, `cost_usd`, `cost_source` (estimate, reported), `latency_ms`, `error`, `external_job_id` |
| `approvals` | The human gate | `production_id`, `decision`, `notes`, `decided_at` |
| `publications` | Per-platform uploads | `platform`, `external_id`, `privacy`, `published_at`, `metadata` jsonb |
| `metrics_daily` | Analytics pulled back in | `publication_id`, `date`, `views`, `watch_hours`, `avg_view_s`, `ctr`, `retention` jsonb, `revenue_usd` |

### Model registry, request hashing and cache

Three pieces come before any provider call (#13). The call path in `.claude/rules/providers.md` uses them in order:
hash, cache lookup, budget check, call, ledger, cache write.

- **Model registry** (`brstudio/config/models.yaml`, loaded by `config/models.py`), covering red line 8.
  - Code asks for a model by registry key (snake_case). Each entry gives:
    - `provider` and the vendor's `model_id`
    - `billing`: `metered`, or `subscription`, which the ledger records as a notional cost
    - `prices` in USD per unit: `input_mtok`, `cached_input_mtok` (cache reads), `cache_write_mtok`,
      `output_mtok`, `video_second`, `audio_second`, `image`, `kchar`, `request` and `web_search_call`
    - optional `limits`: clip seconds, output tokens, characters, images per request (`max_images`) and the
      most tokens one image costs (`max_image_tokens`)
    - `priced_at` and the pricing page's `source`
  - An optional `providers:` section holds account limits per provider: `max_concurrent`, the calls in flight at
    once across all its models (Higgsfield: 2 until its plan's limit is checked). `registry.max_concurrent(p)`
    gives 1 for a provider without an entry. Stages that fan out size their semaphores from it.
  - Prices are exact `Decimal`s, and the file is strict: unknown fields, bad units and negative prices fail with
    `where: what` problems.
  - `registry.get(key)` raises `UnknownModelError`, naming the keys that exist.
  - The file ships inside the package. Each adapter (#16–#20) adds its own entries from the vendor's current
    docs.
  - `tests/test_no_vendor_model_ids.py` fails if a registered id, or anything shaped like a vendor model id
    (`gpt-…`, `claude-…`, `eleven_…`, `kling…`), appears in `brstudio/**/*.py`.
- **Shared YAML reader** (`config/yaml_file.py`). Both hand-edited files, the brand bible and the registry, are
  read through it. It rejects repeated keys and values JSON can't hold, then hands JSON to the strict model.
- **Hashing** (`brstudio/hashing.py`):
  - `canonical_json()` gives one text per value: sorted keys, compact, UTF-8, no NaN, string keys only.
  - `sha256_hex()` and the streaming `sha256_file()` cover bytes and files.
- **Request hash** (`providers/request_hash.py`) is the SHA-256 of the canonical JSON of the format version, the
  provider, the vendor model id, the params, and each input file's role and SHA-256.
  - Dict order doesn't matter. Any change to the model, a param or an input file's content gives a new hash.
  - `provider` must be a registered `Provider`, so a misspelt name such as `OpenAI` fails instead of hashing
    apart.
  - The vendor id (not the registry key) is hashed, so remapping a key never serves the old model's answer.
  - A test pins one known hash. Changing the format means bumping `FORMAT_VERSION`, never silently orphaning the
    cache.
- **Cache** (`providers/cache.py`, `ResponseCache` rooted at `library/_cache/`):
  - JSON responses live at `responses/<h[:2]>/<h>.json`, keyed by request hash.
  - Media lives at `blobs/<d[:2]>/<d>`, keyed by the SHA-256 of exactly the bytes stored, so identical files share
    one entry.
  - A file is hashed in the same pass that copies it, so a source still being written can't be filed under the
    wrong hash. Storing the same bytes again replaces the entry, which repairs a damaged copy.
  - Every write goes to a temp file in the same folder, is fsynced, then renamed into place (`brstudio/files.py`,
    which the artifact store uses too). A crash leaves no readable entry, and a failed rewrite keeps the old one.
  - Keys must be 64 hex characters, so they can't escape the folder.
  - A corrupt entry (bad JSON or bad UTF-8) raises `CacheError` rather than counting as a miss, and
    `blob_path(..., verify=True)` re-hashes the file.
  - The folder isn't fsynced after the rename, and macOS fsync doesn't force the disk cache, so a power cut can lose
    a just-written entry. For a cache, that only costs a repeat call.

### Cost ledger and budget

Red line 5 lives in `brstudio/providers/`:

- `CostLedger` (`ledger.py`) works in the caller's session, and the caller commits.
  - `record()` writes one `provider_calls` row. It rounds the cost *up* to $0.0001, so the ledger never under-counts.
  - `spent(production_id)` sums that production's calls to 4 decimal places. Failed calls count, because a provider
    may still charge for them.
  - `summary()` breaks the spend down by provider and model, which is what `br cost <slug>` prints.
- `BudgetGuard.check(production, estimate)` (`budget.py`) runs before every paid call.
  - It raises `BudgetPausedError` once spent ≥ 90% of `budget_usd`: the stage pauses and escalates.
  - Otherwise it raises `BudgetExceededError` if spent + estimate > budget. A call landing exactly on the budget is
    allowed.
  - Both derive from `BudgetError` and carry the budget, spent and estimate amounts.
- The guard reads spending through a `SpentSource` protocol, so unit tests use a fake. On its own it doesn't
  reserve anything; the call pipeline does (below).
- `CostLedger.finish()` moves a `submitted` row to `succeeded` or `failed` with its final cost. Its latency is the
  time since the row was written, measured by the database, so a resumed job still gets its whole duration.
  `attach_job_id()` and `open_job()` let a rerun find an unfinished async job.

### Call pipeline

Every paid call takes one path (#14), in `brstudio/providers/`:

```
request hash → cache lookup → reserve (budget check) → call with retries → finish ledger row → cache write
```

- **Cache first** (`pipeline.py`, `CallPipeline`). A hit returns before the budget check, so it's free even while a
  production is paused, and it writes no ledger row.
- **Reservation** (`call_ledger.py`, `PostgresCallLedger`). It locks the `productions` row, runs the budget guard,
  and commits a `submitted` row that carries the estimate. Two calls fanned out at once can't both pass, and in-flight
  spend counts toward the 90% pause ([ADR 0010](adr/0010-budget-reservations-under-a-production-lock.md)). Each step
  is its own short, committed transaction. `pause_fraction` is a constructor argument (default 0.90).
- **One row per logical call.** Retries don't add rows. The final cost is the provider's reported cost
  (`cost_source = reported`), or else the estimate. A failed call costs what the provider reported, or $0 if it
  refused the request with an HTTP error status, or the estimate if there was no answer.
- **Retries** (`retry.py`, `RetryingSender` around `httpx.AsyncClient`):
  - only 429, 5xx, timeouts and connection failures are retried; a 3xx is an unexpected response
  - a policy with `resend_unanswered=False` doesn't resend a request that may have reached the vendor (a read
    timeout, a connection dropped mid-answer); only failures before it left (connect, pool) are retried
  - `Retry-After` (seconds or an HTTP date) is waited exactly, up to `max_retry_after_s`
  - otherwise the backoff is exponential with full jitter
  - any other 4xx fails at once
  - every failure becomes a typed `ProviderError` (`errors.py`), which says whether it's `retryable` and whether
    the provider `rejected` the request
- **Async jobs** (`jobs.py`, `CallPipeline.run_job`):
  - submit, then commit the job id on the row before the first poll
  - poll at a growing interval (`PollPolicy`) until a deadline
  - once the job is accepted, only `ProviderJobFailedError` closes its row. Any other error while polling (the
    deadline's `ProviderPollTimeoutError`, a failing status endpoint, no answer) leaves it `submitted`. Running the
    same call again finds that open job and polls it instead of resubmitting.
  - a `submitted` row whose job id was never saved stays counted until `br resume` (M5) reconciles it
- **Time** comes from an injected `Clock` (`clock.py`), so tests use a fake that never sleeps.
- **Capabilities** (`base.py`) are the protocols stages call: `TextLLM` (free and structured text), `Critic`,
  `SpeechSynthesizer`, `Aligner`, `MusicGenerator`, `SfxGenerator`, `ImageGenerator` and `VideoGenerator`. Results
  carry a `CallReceipt`, and generated media carries the `LicenceTerms` it was made under.
- **Offline mode and fakes** ([ADR 0011](adr/0011-fake-providers-ship-in-the-package.md)).
  `factory.py:build_providers(settings, services=)` gives a run one provider per capability (a `Providers` bundle).
  - With `BR_OFFLINE=1` or `br --offline`, it returns the fakes in `providers/fakes/` and never calls a real factory.
    Every real adapter also calls `offline.require_online()` in its constructor. That's a leaf module, because
    `factory.py` imports the adapters.
  - Online, it builds each adapter from `REAL_ADAPTERS`, handing each factory a `ProviderContext`: the settings,
    the cache, the model registry and the run's `Services` (call ledger, shared `httpx.AsyncClient`, `SecretStore`,
    clock). The caller owns the services and closes the client. Vendor issues #16–#20 filled `REAL_ADAPTERS` in, so
    every capability has one. A test can leave one out, and an online run then raises `ProviderUnavailableError`
    naming what's missing.
  - Fakes are deterministic, record their requests, cost $0, write no ledger row and never touch the response
    cache.
  - Text and critic fakes return the contract samples, and the critic passes gates by default.
  - Media fakes make real files with FFmpeg lavfi into the blob store: 48 kHz WAV, PNG at the requested size, and
    1920×1080 30 fps `mpeg4` video.
  - Fake media has `licence=None`, so it can never be published.
- **OpenAI** (`providers/openai/`, #16): `OpenAIText` is the `TextLLM`, on the Responses API (`POST /v1/responses`).
  - `wire.py` maps a `TextRequest` to the request body (`store: false`; with `web_search`, the hosted `web_search`
    tool and a `max_tool_calls` cap) and parses the response into a `Reply`: the joined `output_text`, any refusal,
    the `url_citation` sources once each in order, and token usage. The cache stores the `Reply`, not the raw body.
  - `schema.py` turns a Pydantic model's JSON Schema into strict structured-output form: every object closed with
    every property required, `const` as a one-value `enum`, and keywords strict mode lacks (`minLength`,
    `maxLength`, formats such as `uri`) dropped, since the answer is validated with the same model anyway. A
    free-form mapping, `allOf` or a fixed-length tuple raises `UnsupportedSchemaError`, so `gate_result` and
    `brand_bible` can't be OpenAI outputs (neither is).
  - `costs.py` reserves an upper bound (input bytes ÷ 3 as tokens, the whole output cap, every allowed search with
    16K tokens of search content) and records the cost from reported usage: uncached input, cached input, output
    (which includes reasoning) and $0.01 per `web_search_call`. Prices are the `openai_text` and `openai_text_mini`
    entries in `models.yaml`.
  - Unusable output (fails validation, a refusal, a status other than `completed`) raises `ModelOutputError` inside
    the pipeline call: the row is `failed` at the reported cost and nothing is cached, so a retry gets a fresh answer
    ([ADR 0013](adr/0013-unusable-llm-output-and-live-keychain-access.md)). It's `retryable`, and carries the
    `problems` a stage feeds back to the model.
  - The key is read from the Keychain before the reservation, so a missing key leaves no ledger row.
- **Anthropic** (`providers/anthropic/`, #17): `AnthropicCritic` is the `Critic`, on the Messages API
  (`POST /v1/messages`, `anthropic-version: 2026-10-21`, the key in `x-api-key`). The registry key is
  `anthropic_critic` (Claude Opus 5.5).
  - A `CriticRequest` holds the rubric and the work only (text, images), never the generator's prompt or
    reasoning (red line 6). The rubric is the system prompt; the user turn holds the images, then the text. The
    adapter adds no prompt text of its own. `effort` is set explicitly (`medium` by default); thinking is always
    on for this model and billed as output. Requests aren't streamed, so the output cap is held to 21,000 tokens
    (`NON_STREAMING_MAX_TOKENS`), which finishes inside the 600 s read timeout.
  - `wire.py` checks each image before anything is reserved (PNG, JPEG, GIF or WebP by its leading bytes, at most
    10 MB once base64-encoded, at most 120 MB for all of a request's images, at most `max_images` per request)
    and raises `UnusableInputError` otherwise. Pixel size isn't checked: Anthropic scales large images down. In
    the request body the hash covers, an image is a placeholder naming its role (`input:image_1`); its SHA-256
    goes in the call's `inputs`. The base64 is filled in only when the request is sent.
  - `schema.py` turns a contract's schema into Anthropic's form: every object closed and fully required, checks
    Anthropic lacks (`minimum`, `maxLength`, `pattern`, ...) dropped and noted in the description, a
    discriminated `oneOf` as `anyOf` (decoding picks the member whose `const` tags match). A free-form mapping
    such as `GateResult.scores` goes over the wire as a list of `{key, value}` entries (allowed key names, from
    `Literal` or enum keys, as an `enum`), which `OutputSchema.decode` turns back before validation; a key given
    twice is unusable output
    ([ADR 0014](adr/0014-anthropic-mappings-as-entries-and-no-refusal-fallbacks.md)).
  - `costs.py` reserves an upper bound (prompt bytes ÷ 3 as tokens, 1,000 tokens for structured output's own
    format prompt, each image at `max_image_tokens`, the whole output cap) and records the cost from reported
    usage: uncached input, cache reads, cache writes and output.
  - A refusal, an answer cut short at `max_tokens`, or one that fails validation raises `ModelOutputError`, as
    for OpenAI (ADR 0013). Refused requests aren't re-run on a fallback model (ADR 0014). A 529 "overloaded" is
    a 5xx, so the sender retries it.
- **ElevenLabs** (`providers/elevenlabs/`, #18, #19), with the key in `xi-api-key`:
  - **Adapters:**
    - `ElevenLabsSpeech` is the `SpeechSynthesizer`, on `elevenlabs_tts` (Eleven Multilingual v2, at most 10,000
      characters a request, speed 0.7–1.2). The narration stage retimes a take by speed, and Eleven v4 ignores
      speed, so v4 isn't used ([ADR 0026](adr/0026-narration-on-multilingual-v2-because-v4-ignores-speed.md)).
      A model's `min_speed`/`max_speed` in `models.yaml` say which speeds it applies; a speed other than 1.0 for
      a model without them, or outside them, is refused before anything is reserved, so a dry run lists it.
    - `ElevenLabsAligner` is the `Aligner`, on `elevenlabs_align`.
    - `ElevenLabsMusic` is the `MusicGenerator`, on `elevenlabs_music` (Eleven Music v2.5, 3–300 s).
    - `ElevenLabsSfx` is the `SfxGenerator`, on `elevenlabs_sfx` (text to sound v3, 0.5–30 s).
  - **Notional cost:** every model is `billing: subscription`. Each call is recorded at a notional API list price
    as an `estimate`, since ElevenLabs reports no usage, and it counts toward the production's budget
    ([ADR 0015](adr/0015-subscription-calls-cost-notionally-against-the-budget.md)). The prices:
    - $0.08 per 1K characters spoken
    - $0.22 per hour of audio aligned
    - $0.15 per minute of music
    - $0.12 per minute of sound effects
  - **Timeouts and retries:** 300 s to read an answer, 600 s for music (a 300 s track is the slowest request).
    ElevenLabs takes no idempotency key, so its senders never resend an unanswered request
    (`RETRY_POLICY`, wired by the provider factory): a retry could generate, and charge, the audio twice.
  - **Audio path** (`media.py`, `AudioRunner`), shared by speech, music and SFX:
    - one POST with a JSON body, answered with the audio file
    - inside the call, the reply is turned into WAV, checked (48 kHz, not empty) and stored in the blob cache
    - only `{sha256, duration_s, sample_rate_hz}` is cached, so a cached answer always names stored audio
    - a reply that fails the check isn't cached; the call fails at its estimate
    - the result carries the terms it was made under, for the stage to capture into `licences`
  - Speech: `POST /v1/text-to-speech/{voice_id}?output_format=wav_48000`, with `text`, `model_id` and the brand
    bible's `voice_settings`.
    - Before anything is reserved, it refuses a placeholder voice, unknown settings and text over `max_chars`.
    - Its terms are the terms of use (last updated 2026-10-09, commercial use on paid plans).
  - Music: `POST /v1/music?output_format=pcm_48000`, with `prompt`, `music_length_ms`, `model_id` and
    `force_instrumental: true` (music cues carry no lyrics).
    - The Music API has no WAV output, so the raw 16-bit PCM is wrapped as WAV.
    - The channel count isn't documented. It's read from the byte count against the length asked for: mono
      within 0.75–1.25×, stereo within 1.5–2.5×. Anything else is unusable.
    - Its terms are the Music Terms (2026-10-09): online and offline commercial use, YouTube included, except
      film, TV, radio and Studio Games, which need Enterprise. No attribution from Starter up. Self-serve plans
      up to Pro are for individual use only.
  - Sound effects: `POST /v1/sound-generation?output_format=wav_48000`, with `text`, `duration_seconds`,
    `model_id`, `prompt_influence` (pinned at 0.3) and `loop: false`.
    - Its terms are the ElevenCreative Terms (2026-10-09): commercial use in productions, but never resold or
      distributed as standalone sound files.
  - Music and SFX refuse a blank prompt, or a length outside the model's `min_clip_s`/`max_clip_s`, before
    anything is reserved.
  - Alignment: `POST /v1/forced-alignment`, multipart with the audio `file` and its `text`.
    - The audio must be WAV. Its header gives the length that prices the call before it's made.
    - The hash covers the audio's SHA-256, and the multipart boundary is derived from it, so the request bytes
      are the same every time.
    - `timing.py` drops the gaps between words, rounds to milliseconds, and trims slips of up to 50 ms (a word
      starting before the previous one ends, or ending just past the audio). The audio's end is floored to a
      whole millisecond, so rounding never puts a word past it. Anything larger is unusable: the call fails at
      its estimate and isn't cached.
    - `AlignResult.loss` carries ElevenLabs' overall alignment loss (lower is better), for a gate's
      `alignment_loss`. The fake aligner reports `None`.
    - The words carry no `line_id`: the narration stage assigns each word its script line to build the
      `Alignment` contract.
- **Higgsfield** (`providers/higgsfield/`, #20, #131): `HiggsfieldImage` is the `ImageGenerator`
  (`higgsfield_image`, Kling Image 4.0 at 2k) and `HiggsfieldVideo` the `VideoGenerator` (`higgsfield_video`,
  Kling 4.0 image-to-video at 1080p). They replaced Soul V2 and Kling 3.0 standard after the first live film
  ([ADR 0027](adr/0027-visuals-on-kling-image-4-and-kling-4-with-per-model-request-bodies.md)).
  - **Bodies** (`bodies.py`): each model family takes its own body, named by the registry entry's
    `request_format`, so switching models is a `models.yaml` edit. Stills: `soul`, `kling_image`,
    `reference_image`. Clips: `kling_sound`, `kling_resolution`, `seedance`. A missing or unknown format raises
    `UnusableModelError` before anything is reserved.
  - **Input files** (`inputs.py`, #138, [ADR 0031](adr/0031-reference-images-and-end-frames-on-higgsfield.md)):
    - a request carries its keyframe, an optional end frame (`VideoRequest.end_frame`) and reference images
      (`ImageRequest.references`, named `@image_1`… in the prompt);
    - each is read once when the request is planned, and the request hash covers its role (`keyframe`,
      `end_frame`, `reference_1`…) and SHA-256. The body names it `input:<role>` until `submit()` uploads it and
      puts in its URL;
    - a request uploads each distinct file once. Uploads aren't reused across requests, because Higgsfield
      doesn't document how long an upload's URL lasts;
    - a format that takes no references (`soul`, `kling_image`) or no end frame (`kling_sound`) refuses them
      before anything is reserved, and `limits.max_images` caps the references.
  - **Key:** one Keychain entry, stored as `<key id>:<key secret>` and sent as `Authorization: Key <id>:<secret>`.
    A key in any other form raises `MalformedSecretError` (which never shows the value) before anything is
    reserved.
  - **Jobs:** every generation is async, through `CallPipeline.run_job`. `POST /<model_id>` (the registry's
    `model_id` is the endpoint path) answers a `request_id`, then `GET /requests/{id}/status` is polled every 2 s
    rising to 10 s (images give up after 10 minutes, clips after 30).
    - Each submission carries a fresh UUID `Idempotency-Key`, so the sender's retries of a lost submit never start
      a second generation.
    - `failed`, `nsfw` and `canceled` end the job at $0 (`cost_source` `estimate`, since Higgsfield reports no
      cost; `ProviderJobFailedError(charged=False)`), because Higgsfield charges only completed requests.
    - A completed request whose output can never be used fails the job at its estimate, because it was
      charged. That covers no output, a non-HTTPS or gone output URL (403/404/410), an empty file, a file FFprobe
      can't read, and a request Higgsfield no longer knows (404/410 on the status). A rerun then submits afresh.
    - Anything that may pass on its own leaves the job open, so a rerun polls it again instead of resubmitting:
      an unknown status, a 5xx or dropped connection after the retries, another 4xx on the status (a bad key),
      or a missing FFprobe.
    - A failed input upload costs $0: no generation was started.
  - **Media path** (`client.py`): when a request completes, the output is downloaded without the key, stored in
    the blob cache and read by FFprobe (`providers/probe.py`, injected as a `MediaProbe` so tests need no FFmpeg),
    all inside the last poll. Only `{sha256, width, height[, duration_s]}` is cached, so a cached answer always
    names stored media. Results report the size and length FFprobe read, not the ones asked for.
  - **Images:** the requested size becomes the model's `aspect_ratio` (1:1, 16:9, 9:16, 4:3, 3:4, 3:2 or 2:3,
    exactly; `kling_image` also takes 21:9).
    - `kling_image` (shipped) sends only `prompt`, `resolution: "2k"` and `aspect_ratio`, and refuses a long
      edge over 2,048 px. A 2k still comes back larger than the 1920×1080 asked for. It takes no seed: a seed (a
      retake) goes into the request hash as `take`, not into the body, so a retake is a new request.
    - `soul`: a short edge up to 720 px asks for `720p`, up to 1080 px for `1080p`, and anything larger is
      refused. `enhance_prompt: false`, the default style id and `batch_size: 1` are pinned. The seed is sent and
      must be within 1–1,000,000.
    - `reference_image` (#138): `kling_image`'s body plus `image_urls`, the references in order, at least one.
      Registry entries `higgsfield_image_references` (Kling Image 4.0 edit, $0.063) and
      `higgsfield_image_references_seedream` (Seedream 5.0 Pro edit, $0.108) take up to 10. Neither is used by
      a stage yet (#139).
  - **Clips:** the keyframe (PNG, JPEG or WebP) is required. Inside `submit()`, after the reservation, it's
    uploaded through a presigned slot (`POST /files/generate-upload-url`, then a `PUT` with only the slot's own
    headers), and its `public_url` is sent as `image_url`. The request hash covers the keyframe's SHA-256, not the
    throwaway URL, and a resumed job never uploads again. The length is rounded up to whole seconds and checked
    against the model's `min_clip_s`/`max_clip_s` (3–30 s shipped). No clip endpoint takes a seed, so a seed is
    ignored.
    - `kling_resolution` (shipped) pins `resolution: "1080p"` and `dynamic_range: "sdr"`, and takes an optional
      end frame (`end_image_url`). It has no sound switch, and the FFmpeg editor uses only a clip's picture, so
      any audio track is ignored.
    - `kling_sound` pins `sound: "off"` and `cfg_scale: 0.5`, and makes 720p. No end frame.
    - `seedance` (#138, `higgsfield_video_seedance`, Seedance 2.5, 4–30 s, $0.6518 a second at 1080p) pins
      `resolution: "1080p"`, `bitrate_mode: "high"` and `generate_audio: false`, and takes an optional end frame.
  - **Cost:** $0.063 a 2k still and $0.1879 a second of 1080p SDR clip, the list prices on each model's API page
    (2026-12-01), recorded as `estimate` because Higgsfield reports no cost. A 30-second film of six ~5 s shots
    (6 s clips with their handles) costs about $7.14 before retakes. Before spending anything, the live smoke test
    (capped at $0.70; its shortest clip alone is $0.56) asks Higgsfield's free `/estimate` about every shape it
    checks, and fails listing each registry price that's too low
    ([ADR 0016](adr/0016-higgsfield-starting-rates-checked-against-estimate.md)).
    - `/estimate` answers `{"usd": …}` for stills (Soul, Kling Image, the edit models), but describes clip
      rates in words (`"type": "description"`). Kling 4.0 and Seedance 2.5 (seen 2026-12-04) list a rate per
      resolution ("1080p: $0.1879"), and the test reads the body's own resolution, SDR only. Kling 3.0 gave a
      720p sound-off rate, read the same way for a body without a resolution
      (`tests/providers/higgsfield/quotes.py`).
    - The earlier models were $0.006 a still and $0.0714 a second (720p, sound off), corrected from the published
      starting rates by the first runs.
    - The offline replays of the live recordings run on the models they were recorded with (Soul V2 and
      Kling 3.0), read from the cassettes (`tests/providers/higgsfield/recorded.py`).
  - **Terms:** the terms of use (last updated 2026-10-23). Outputs may be used commercially, and Higgsfield may
    train on them.
- **Cassettes** (`tests/cassettes/<vendor>/`) replay through vcrpy (`tests/providers/cassettes.py`):
  - Replay only, with `authorization`, `x-api-key`, `xi-api-key` and Higgsfield's legacy `hf-api-key` and
    `hf-secret` headers filtered. A test checks that no cassette holds one.
  - Request bodies are compared as JSON values, or byte for byte when they aren't JSON (multipart).
  - OpenAI and Anthropic cassettes are JSON. ElevenLabs and Higgsfield cassettes are YAML, because they carry
    binary media (`!!binary`), which JSON can't hold.
  - The cassettes beside the tests are hand-written from the documented shapes, for the error paths and exact
    request shapes they pin.
  - **Recorded cassettes** (`<vendor>/live/`) come from `make smoke-live`. The live tests record every call
    through `recording_vcr`. Recording, and replaying them, also:
    - keeps only `content-type` among response headers
    - replaces account fields in JSON bodies (`xi_api_key_preview`, `user_id`, ...) with `FILTERED`
    - strips the query string from any URL to a host other than a vendor's API (signed CDN and storage
      links), in request URIs and inside JSON request and response bodies, so a replayed request still matches
    - on storage hosts (`*.cloudfront.net`, `*.amazonaws.com`) also replaces the first path segment, the
      account's id, with `FILTERED`
    - replaces any image or video body over 64 KB, sent or received, with a tiny stand-in of its kind (a 1x1
      PNG, a few bytes for a clip). Higgsfield's first recording was 12 MB, its 2.4 MB still stored twice.
      Audio stays real, because its length is checked against its bytes.
  - Each vendor's `smoke.py` holds the smoke steps and checks. The live test runs them for real, and
    `test_recorded.py` replays them offline (`live_cassette_vcr`); Higgsfield's replay reads sizes from a fake
    FFprobe. The music tests replay the recorded 3 s bed, the API's minimum.
  - `tests/providers/test_recorded_auth.py` replays the doctor's auth checks against the recorded real answers
    (the alignment probe's multipart boundary is fixed so its bytes repeat).
  - `higgsfield/live/estimates.yaml` is kept as a reference only: its quotes upload a keyframe FFmpeg draws,
    whose bytes vary with the FFmpeg build, so it can't replay byte for byte.
- **Live tests** read keys through the `live_secrets` fixture, which loads the macOS Keychain backend by name for
  tests marked `live` only, without installing it as keyring's active backend (ADR 0013).
  - `make smoke-live` runs all of them with `--budget-usd 2`. The first live test creates a
    `smoke-live-<UTC time>` production in the configured (dev) database, with that budget
    (`tests/live_ledger.py`, ADR 0017).
  - Every live call is reserved and recorded under it in `provider_calls`, so the budget guard caps the whole
    run, and pauses it at 90%. Each test also asserts its own share stays under $0.50.
  - The run ends with the ledger summary, and `uv run br cost <slug>` shows it later. Without Postgres, live
    tests fail before spending anything.
  - The first run (2026-12-01) cost $0.2537 over 10 calls, in about 2.5 minutes. Higgsfield's clip was $0.2142
    of that.
- **Licences** (`licences.py`, `LicenceRecorder.capture()`) records provider terms in `licences`, one row per
  (provider, terms URL, version), in the caller's session. Terms that contradict the recorded row on commercial use
  are refused.

The filesystem mirrors this layout ([ADR 0012](adr/0012-numbered-library-folders-linking-into-the-cache.md)):

- **One numbered folder per video:** `library/NNNN-<slug>/{research,script,storyboard,images,video,audio,edit,renders,publish}/`.
  - NNNN is the next sequence number (0001, 0002, …), so the folders sort oldest first.
  - `library.py:create_numbered_folder()` assigns the number under a lock, counting across all slugs. Its
    `at_least` floor lets a caller skip numbers the database already holds.
  - The production row stores the number as `folder_number`, and `store/productions.py:production_folder()` derives
    the folder from the row, so the folder is found from the slug alone
    ([ADR 0018](adr/0018-production-records-folder-number-versioned-artifacts-store-layer.md)).
- **A content-addressed `library/_cache/`** holds every provider response, keyed by `request_hash`, and every media
  file, keyed by its SHA-256. A rerun never pays twice for the same prompt.
- **Readable names inside a video folder** (`video/sh01.mp4`, `audio/narration.wav`) are hard links to the cache
  blobs, made by `library.py:link_into()`. They take no extra disk space, and become copies only across disks.
- **Starting a production** (`store/productions.py:create_production()`, behind `br new <topic> --minutes N
  [--pillar] [--slug]`):
  - The slug comes from the topic (`slugify`: ASCII letters and digits, lowercased, hyphens between), or from
    `--slug`, which must already be a valid slug.
  - A taken slug is refused before any folder is made.
  - The number is one above both the highest folder on disk and the highest `folder_number` in the database.
  - The folder and its subfolders come first, then the idea row (`in_production`) and the production row, which
    are committed. If the commit fails, the folder is removed.
- **`ArtifactStore`** (`store/artifacts.py`) saves a contract as `<subfolder>/<kind>.v<N>.json` plus an `artifacts`
  row, in the caller's session.
  - `save()` locks the production row, takes the next version of that kind, writes the file atomically and records
    its SHA-256.
  - Each kind has one subfolder (`ARTIFACT_FOLDERS`): dossier and fact check in `research`, script in `script`,
    storyboard in `storyboard`, alignment, narration and sound plan in `audio`, edit plan in `edit`, QC report in `renders`, packaging in `publish`.
    Gate results, asset refs and the brand bible aren't production artifacts, so they're refused.
  - `load_latest(production, Model)` re-hashes the newest file before validating it. A missing file, a hash
    mismatch, or a file the model no longer accepts raises `LibraryIntegrityError`.
- **`AssetStore`** (`store/assets.py`) records a provider's `GeneratedMedia`.
  - `register()` hard-links the blob at a readable name inside one of the subfolders (`video/sh01.mp4`).
  - It captures the media's licence with `LicenceRecorder` and inserts the row in the same transaction.
  - The kind comes from the media: video has a length and a size, audio a length, an image a size.
  - Registering the same bytes at the same name again returns the existing row. Other bytes there are refused.
  - `verify()` re-hashes the file and raises `LibraryIntegrityError` if it's missing or changed.
  - Every path read back from a row goes through `safe_relative_path()` again before it touches the disk.
- **`br status <slug>`** prints the production, its folder, each saved artifact version (kind, version, schema,
  path, short hash) and the asset count.
- **`br demo`** runs every fake provider once ($0, offline) into its own sequence, `library/_demos/NNNN-offline-demo/`.
  It writes named files and a `manifest.json` with each file's SHA-256.

## Pipeline stages and quality gates

There are 16 stages. Each one reads typed inputs, writes a versioned artifact and ends in a gate. If the gate fails, the stage retries with the gate's feedback in the prompt. Once the retry budget is used up, it takes its fallback, and only then escalates. Thresholds live in `brstudio/config/gates.yaml` and start conservative.

| # | Stage | Produces | Automated gate | On failure | Level |
| --- | --- | --- | --- | --- | --- |
| 1 | Trend intelligence | Scored `ideas` | Not a duplicate of the backlog or published videos. Pillar mix stays within ±10% of 40/35/25. | Drop the idea | L3 |
| 2 | Research | Dossier: claims plus cited sources | Every key claim has 2+ independent sources from the allowed domain tiers | Research again with a narrower query | L2 |
| 3 | Script | Chapters, narration and hook | Critic-model rubric (hook in the first 15 s, pacing, clarity, originality) at or above threshold. Length within ±10% of target. Every claim links to a `claims` row. | Rewrite with the critique, up to 3 times | L2 |
| 4 | Fact-check | Claim verdicts | A different model re-verifies each claim. No *contested* claim is left in the narration. | Soften or cut the line, then re-gate the script | L2 |
| 5 | Packaging | 10 titles, description and 3 thumbnail concepts | Title length and banned-word list. Thumbnail concept matches the brand bible. | Regenerate | L3 |
| 6 | Storyboard | Scenes, shots, prompts, camera and atmosphere | Schema-valid. Every narration line is covered. Shot durations fit each provider's clip limits. | Regenerate the failing scenes | L3 |
| 7 | Narration | Voice per chapter plus word timestamps (forced alignment) | No clipping. Alignment loss under threshold. Duration within ±5% of the storyboard. | Re-synthesize the chapter | L3 |
| 8 | Visual generation | Keyframe image, then image-to-video per shot | Vision-model score for prompt adherence, artifacts, stray text or watermarks, and style consistency. FFprobe spec check. | Up to 3 retries, then a fallback model, then a motion-on-still fallback | L2 |
| 9 | Music and SFX | Chapter beds and spot effects | Duration and loudness in range. Licence row captured. | Regenerate | L3 |
| 10 | Edit plan | `edit_plan.json` | Schema-valid. No gaps or overlaps on the timeline. Every asset exists and its hash matches. | Treated as a bug: fail loudly | L3 |
| 11 | Assembly | Master render (16:9) | FFprobe: resolution, fps and duration. Integrated loudness on our target. Caption drift under 100 ms. | Retry with the adapter, then the FFmpeg fallback | L2 |
| 12 | QC | QC report | Sampled-frame vision review. Speech-to-text transcript diffed against the script. Rights ledger complete. Similarity to our past videos under threshold. AI-disclosure flag set. | Regenerate the flagged shots, then reassemble | L2 |
| 13 | Shorts | 3–5 vertical cuts | A hook in the first 2 s. Reframe crop keeps the subject (vision check). | Pick the next candidate segment | L3 |
| 14 | **Review** | Approval record | **Human**: watch the master and shorts and read the QC report. Approve, or reject with notes. | Notes become targeted reruns (per shot, line or title) | **L0** |
| 15 | Publish | Uploads (private, then scheduled public) | Approval record exists. Metadata and disclosure set. | Retry. Alert after 3 failures. | L3 |
| 16 | Analytics | `metrics_daily` | Daily pull succeeds | Retry the next day | L3 |

**Discernment rule:** the model that grades an output is never the one that produced it. Gates 3, 4, 8 and 12 use a separate critic call (Claude) with its own rubric prompt. The critic sees the brand bible but never the generator's reasoning.

### How stages run (`br run`, #23, #24)

- **A stage** (`brstudio/stages/<name>.py`) exposes three functions, bound in a `StageSpec` (`stages/base.py`):
  - `inputs(ctx, upstream)` builds its typed inputs from the production and the earlier stages' artifacts
    (`Upstream.require(Model)`)
  - `run(ctx, inputs)` makes the artifact through `ctx.providers` only
  - `gate(ctx, artifact)` returns a `GateResult`
- **`StageContext`** carries:
  - the production's brief (id, slug, title, target minutes, and its library `folder`, which a gate may read)
  - the `Providers`, the brand bible and the model registry (for limits such as clip lengths)
  - the stage's `gates.yaml` entry
  - `upstream`: the earlier stages' artifacts, so a gate can check against them
  - the attempt number and, on a retry, the last gate's feedback and the `previous` attempt's artifact
  - `offline`: whether the providers are the fakes, whose media has no licence (from settings, through `RunSetup`;
    [ADR 0022](adr/0022-music-gate-checks-the-beds-terms-and-lets-fakes-through-offline.md))
  - `brand_dir`: the brand bible's folder, which the files it names (such as the LUT) are relative to
  - `scratch`: a folder the runner made for this stage, on the library's disk, where a stage writes a large file
    such as a render ([ADR 0024](adr/0024-renders-reach-the-library-through-a-runner-scratch-folder.md))

  It holds no database session, so a stage can't write state.
- **Gates in M3 are stubs or deterministic.**
  - `schema_gate()` re-validates the artifact against its contract (score `schema_valid`). The script's gate
    is only that until the critic arrives (#41).
  - The storyboard's gate is deterministic (below).
- **Gate config** (`brstudio/config/gates.yaml`, loaded strictly by `config/gates.py`) gives each stage:
  - its `autonomy` (L0–L3)
  - its `max_attempts`
  - named `thresholds`, read with `StageGate.threshold(name)`; a missing one is an error naming the ones set

  The runner refuses an L0 stage outright until approvals exist (M9).
- **Prompts** are `prompts/<stage>/<name>.v<N>.md`, loaded by `stages/prompts.py`:
  - YAML front matter declares `inputs`, `output_schema` (an artifact kind) and `model_role`
  - the body is Jinja2 with `StrictUndefined`, and rendering takes exactly the declared inputs
  - golden renders live in `tests/fixtures/prompts/`
  - a change is a new version file, which also changes the request hash
- **The runner** (`orchestrator/runner.py`) runs `PIPELINE` (`orchestrator/run.py`) in order. For each stage:
  1. An L0 stage is refused. If the production already has a saved artifact of the stage's kind, it loads
     it (hash-checked) and passes it on without calling anything ([ADR 0019](adr/0019-br-run-reuses-the-production-and-skips-saved-stages.md)).
  2. Otherwise it runs `inputs → run → gate`. On a pass it saves the artifact through `ArtifactStore` and
     commits. A stage that makes media returns `Made(artifact, media)`: each `NamedMedia` (library name,
     `GeneratedMedia`, model key) is registered through `AssetStore` in the same transaction, with its licence
     and maker (none for a fake's media). Files a stage derived (`Made.files`, `DerivedFile`: a library name and
     bytes, such as an alignment as JSON) are written into the production folder just before that transaction
     (`store/derived.place_derived`: atomic, never replacing other bytes, no `assets` row; the artifact names
     them by path and hash). Files a stage left in its scratch folder (`Made.moves`, `ScratchFile`: a library name
     and hash, such as the master render) are hash-checked and renamed into the production folder at the same
     point (`store/derived.place_scratch`, with a copy fallback across disks). Each stage that runs gets its scratch
     folder under `library/.scratch/`, which the runner removes when the stage is done, passed or not. A failed gate
     registers, writes and moves nothing
     ([ADR 0020](adr/0020-stages-hand-media-to-the-runner-and-narration-holds-fitted-shots.md),
     [ADR 0023](adr/0023-narration-writes-alignment-files-handed-to-the-runner.md),
     [ADR 0024](adr/0024-renders-reach-the-library-through-a-runner-scratch-folder.md)).
  3. A failed gate gets **one retry** if the stage's `max_attempts` is 2 or more and the gate didn't escalate.
     The retry's context carries the feedback, the previous artifact and the media it made (`previous_media`), so a
     stage can keep the parts that passed. If that also fails, `StageGateError`
     stops the run and nothing is saved.
     - Running it again makes the same requests, which the response cache answers with the same outputs, so it
       fails the same way at no cost.
     - Until M5's fallbacks, start a new production (`--slug`) or change the inputs to move on.

  Sessions are short, so no transaction stays open across a provider call. Full retry budgets, fallbacks,
  escalation and `stage_runs` are M5 (#35–#37).
- **`br run "<topic>" --minutes N [--pillar] [--slug] [--look] [--budget] [--stop-after] [--offline] [--dry-run] [--yes] [--brand]`**:
  - finds the production by slug or starts it (`find_or_create_production`); an existing slug with another
    topic, length, pillar or look is refused. Every stage's `gates.yaml` entry is checked before that.
  - `--look <name>` picks a brand-bible look; an unknown one is refused with the known looks listed. A new
    production records it (or the default look), and a rerun keeps it
    ([ADR 0032](adr/0032-named-looks-a-keyframes-stage-and-stop-after.md)).
  - `--stop-after <stage>` runs the pipeline up to and including that stage, the estimate too. `--stop-after
    keyframes` saves the stills and pays for nothing after them; a rerun without it reuses them at $0.
  - **estimate first** (`orchestrator/dry_run.py`, [ADR 0025](adr/0025-br-run-estimates-on-priced-fakes-in-a-rolled-back-rehearsal.md)):
    unless `--offline`, it rehearses the run on the fakes wrapped by `providers/priced.py`, so every request is
    priced by the real adapter's pure `estimate_cost` (`providers/estimates.py`; $0 when the response cache
    holds the answer). The rehearsal's rows are rolled back (one transaction, savepoint sessions) and its files
    go to a throwaway root under `library/.scratch/`; an existing production's folder is hard-linked in first, so
    saved stages are reused and cost nothing. It prints the stages to run, one line per provider and model, and
    the total against the budget. Its logs carry `dry_run=true` and show below ERROR only with `-v`.
    - a request a real adapter would refuse (a placeholder voice, an over-long prompt) is listed instead of
      priced; the run exits 1 before spending anything
    - `--dry-run` stops after the estimate; a live run asks "Spend about $X?" unless `--yes` or the estimate is
      $0.00 (a finished production's rerun)
  - builds the providers (fakes offline; online, the real adapters on one `httpx` client and the Postgres call
    ledger), then runs the pipeline
  - prints each stage's artifact (written or reused), this run's calls and cost (the ledger before and after)
    next to the estimate, and the `br cost` totals
- **`--budget USD`** on `br new` and `br run` (#144) sets a new production's `budget_usd` (the column default is
  $20), or changes an existing one's (`store/productions.set_budget`). A budget below what the ledger says is spent
  is refused, naming the amount. The dry run's rehearsal applies it too, so the estimate is checked against it.
- **`br retake <slug> <shot>… [--seed N] [--prompt-file PATH | --note TEXT…]`** (`orchestrator/retake.py`, #147) redoes stills
  after `--stop-after keyframes`, before any clip is paid for.
  - `plan_retake` loads the newest storyboard and keyframes. It refuses, before any call:
    - an unknown production or shot;
    - a production without stills;
    - one that already has a later stage (narration, visuals…), built on the old stills.
  - Each still is asked as the keyframes stage asks it (`stages/stills.py`: the look's model, references and
    prompt), as the shot's next take: its seed plus one, or `--seed`.
  - `--prompt-file` (one shot) replaces the shot's storyboard prompt. It runs the storyboard's prompt checks
    first (`storyboard.prompt_problems`: the word limit and a repeated lead-in).
  - `--note TEXT` (#153, repeatable, one shot) appends instructions to the shot's own prompt, each ending its
    sentence, for that production only: nothing goes into the pipeline's prompts. It can't be combined with
    `--prompt-file`. A combined prompt past the word limit is refused, saying by how many words. The result then
    takes the `--prompt-file` path: the same checks and a new storyboard version.
  - `estimate_retake` prices the stills, as the dry run does. The CLI asks before a paid call; offline it
    uses the fakes.
  - `run_retake` makes them through the providers. In one transaction it saves a new keyframes version with
    only those shots replaced (and a new storyboard version for an edited prompt) and registers the files.
    The next `br run` reuses them as the newest of their kinds (ADR 0019).
  - **`--reference IMAGE`** (#149) sends extra images after the look's references, such as a layout the still
    should follow.
    - It's refused before any call on an image model without `max_images`, past that limit, or for a missing
      file.
    - It warns when no prompt names the extra (`@image_N`).
  - **`--subject NAME`** (#162, `orchestrator/retake_subject.py`) redoes a recurring subject's reference
    still (#158) and the still of every shot that is sent it, since those shots copy a wrong reference.
    - The reference gets its next take (or `--seed`), and each shot its own next take, so none is a cache hit.
    - `--note TEXT` is added to the reference's prompt, which code builds from the visual note, for this take
      only; the storyboard is unchanged.
    - The estimate prices the reference and each shot's still (the shots as they'd be sent with the old
      reference: the new one doesn't exist until it's made, and the new takes keep both off the cache).
    - One new keyframes version saves the new reference (with its seed) and those shots; the rest stay.
    - Refused, before any call, with shot names, `--prompt-file` or `--reference`, for a subject without a
      saved reference (naming those with one), or once a later stage is saved.
- **`br try still | clip`** (`orchestrator/tryout.py`, #144) makes one paid still or clip for style frames and
  model shoot-outs:
  - `estimate_try` prices it with the real adapter's pure `estimate_cost`, as the dry run does. That also refuses
    anything the adapter would refuse, before any call: a reference on a model without `max_images`, an unreadable
    file, an end frame on a model whose body takes none, a model of the wrong kind.
  - It prints the estimate and asks before a paid call (`--yes` skips the question; a cached answer is $0).
    `--offline` uses the fakes.
  - `run_try` sends it through the providers like a stage's call (cache, ledger, budget check), under the
    production `--slug` names (`try` by default, made on first use with `--budget`).
  - The file is registered as an asset, `images/try-<sha8>.<ext>` or `video/try-<sha8>.mp4`, in that production's
    numbered folder, with its licence and model.
- **Script v0** (`stages/script.py`, `prompts/script/script.v1.md`):
  - asks `openai_text` for a `Script` as structured output, at `minutes × words_per_minute` words with the brand
    bible's hook window and banned claims
  - lines cite no claims until the research dossier arrives (#40)
  - a retry prompt (attempt 2 and later) lists the last gate's feedback
- **Storyboard v0** (`stages/storyboard.py`, `prompts/storyboard/`):
  - asks `openai_text` for a `Storyboard` from the script (`storyboard.v13`), with the brand bible's shot
    lengths kept inside the clip limits of the look's video model
  - v2 (#123, [ADR 0029](adr/0029-storyboard-2-0-directs-motion-and-one-film-style.md)) asks for:
    - each keyframe `prompt` written as a real photograph within `max_prompt_words`: literal nouns, camera and
      lens, real light, daylight or twilight where the narration allows
    - the film's look written once, in `style`; a rewrite returns the same `style`
    - anything the models tend to add (aurora, beams, flares, text) listed in `negative_prompt`, which visuals
      adds to both the keyframe and the clip prompt
    - a `motion` line per shot: what moves, at what pace, and what stays rigid (no astronomical object visibly
      moves; clouds, water, plants and people may)
  - v3 (#136, [ADR 0030](adr/0030-channel-look-in-the-brand-bible-and-cinema-still-prompts.md)) keeps those
    rules and adds art direction:
    - a hero idea in every shot (a sense of scale, an unusual viewpoint, the impossible thing as the subject),
      motivated dramatic light and a layered composition
    - each `prompt` opens as a cinema still ("Film still from a large-format science documentary, shot on
      ARRI Alexa 65 …"), and describes what the eye sees rather than the physics behind it
    - when the brand bible sets `look.style`, the prompt gives it as the fixed look and the stage writes it
      into `style` (`with_look`), so every video shares the channel's grade
  - v4 (#139, [ADR 0032](adr/0032-named-looks-a-keyframes-stage-and-stop-after.md)) follows the production's look:
    - the lead-in leaves the prompt: the model is shown it, and writes what follows (50 to 90 words); code adds it
    - the look's style is always fixed, and written into `style` by `with_look`
    - a `restrained` look keeps v2's motion rules; an `animated` one directs action and performance (subjects
      act, things travel through the frame, secondary motion, characters and vehicles when the topic needs them)
    - every look varies its scale cues (a person only where it serves the shot), and the medium follows the look's
      lead-in and style rather than fixed photographic wording
  - v5 (#141) adds, for every look:
    - **physics and geometry**, the user's standing rule: before writing a shot, the model works out how each
      impossible subject would really look from that camera position and time, and writes it concretely. It
      covers perspective and haze, one light source that agrees with every shadow, consistent scale, a level
      horizon and true reflections, and the usual mistakes named in `negative_prompt`.
    - **the rings as the worked example**, tested in #140's style frames:
      - along the ring, a slim straight wedge rising from one point on the horizon;
      - broadside, a vast band with its ends out of frame;
      - never a rainbow, never at the equinox, and Earth's shadow gap at night.
    - **realism's space-shot fixes from #136's film:** Earth stays recognisable; rings pass in front of or
      behind the globe, never through it; the narrated phenomenon stays visible.
    - **in `motion`:** "the camera" is the viewpoint, never a vehicle the narration doesn't name, and
      gravity, momentum and orbits behave as they do.
  - v6 (#152, [ADR 0034](adr/0034-no-topic-specific-instructions-and-per-film-visual-notes.md)) holds nothing
    specific to one topic:
    - v5's rings worked example, the Earth and Saturn rules and the rings in its motion rules are gone. Every
      generic rule stays, with examples from many fields.
    - **visual notes come first:** for each recurring or impossible subject of the film, the model writes how it
      really looks (shape, size, material, light), how it moves, and the wrong shapes image models give it. Every
      shot that shows the subject then uses the same words and puts those pitfalls in its `negative_prompt`. The
      notes are saved in `visual_notes`; a scene retry keeps them.
    - `tests/prompts/test_generic_prompts.py` checks that no content word dominates the live prompts.
  - v7 (#159) keeps the film's impossible trait visible. In #0014, the note for photosynthetic skin asked for an
    undertone that was "barely discernible", to avoid body paint, so the premise never showed on screen. Now:
    - the note shows the trait clearly, at the strength physics gives it, and never softens it until the viewer
      can't see it
    - `pitfalls` rule out the cartoon version of the trait, never the trait itself
    - a third worked note, for an impossible subject, shows the method
    - the scenes prompt stays `scenes.v6`, which copies the notes back unchanged
  - v8 (#158, [ADR 0035](adr/0035-recurring-subjects-get-a-reference-still.md); contract 2.2, scenes prompt `scenes.v7`):
    - each shot lists the visual notes' subjects it shows in `subjects`, by the notes' exact names (a subject
      partly in frame counts), so the keyframes stage can send each recurring subject's reference still
    - a shot carries a note's defining traits for every part of the subject in frame, never a partial version
      (in #0015 a shot named the colour on the forearms only, and the face came out ordinary)
  - v9 (#157, [ADR 0036](adr/0036-painted-close-shots-wording-look-exclusions-and-no-micro-detail.md); scenes
    prompt `scenes.v8`): for a non-photographic look, a shot describes forms, light and colour, not
    microscopic surface texture (hairs, pores, fibres, scuffs), which the image model renders as a photograph
    whatever the style says; the photographic branch is unchanged
  - v10 (#166; scenes prompt `scenes.v9`), three physics rules for every look, from #0018's stills:
    - bodies as they are: a person has two arms, a hand works on the same person's other arm, never its own,
      and a shot using both says which hand does what (both hands pinching a cuff on one forearm gave the
      figure three arms)
    - the exact species: a note names the features that tell a species or kind apart from its look-alikes,
      and every shot repeats them; a shot of one without a note names them in its `prompt` (a grape leaf
      drawn from its lobes alone came out as a maple leaf)
    - noted qualities never in silhouette: a subject with a defining colour or marking is never lit only
      from behind; the quality faces the main light or a fill from the camera's side, since a rim light shows
      only its edge (a backlit hand lost its noted colour)
  - v11 (#170; scenes prompt `scenes.v10`), one more physics rule, close shots of a body part, from #0023's
    stills:
    - one simple action the image model draws well (holding, resting, touching, pressing); for fine work
      with cloth, string or small parts, the moment just before or after it, and `motion` keeps to the same
      simple action (turning back a cuff came out as two hands wringing a loose sheet)
    - a held or touched thing is sized next to the fingers or palm, so it can't grow (the cuff became a sheet)
    - a resting limb puts its weight on its support, and the prompt says where they meet (a forearm meant to
      lie on a sill floated above it)
    - the limb runs out of the frame toward its body, and a sleeve, a shoulder, a hip or the line of the limb
      shows the body going on, never an empty sleeve
    - the "which hand does what" example in bodies as they are is now a bandage pressed on, not a watch
      fastened, so it stays a simple action
  - v12 (#172, [ADR 0037](adr/0037-subject-references-only-for-living-beings-whose-identity-drifts.md); scenes
    prompt `scenes.v11`, storyboard 2.3): each visual note sets `reference`, true only for a person or animal
    whose face, markings, hair or clothing must match across shots. Objects, plants, places and phenomena are
    held by their words, since a reference still fixes its subject's pose and framing (a leaf asked for
    edge-on copied its reference's face-on view in five takes). The example notes set it to false
  - v13 (#173; scenes prompt `scenes.v12`), plain shot prompts, from #0024's stills:
    - a few short sentences, in order: the subject and what it does, where it is, then the light; one thing
      per sentence; a body by its pose, never a list of anatomy; one colour per surface
    - each object is placed by what it touches or where it is next to the subject, never along a line (a
      bench edge that "leads past her shoes toward a doorway" left a lone shoe by the doorway)
    - framing replaces the leading line: the shot says where the subject sits in the frame
    - a recurring subject repeats its note's identifying words but not a place in the frame, and a note's
      `appearance` no longer fixes one, so each shot sets its own framing and view
  - **gate:** `find_problems` checks, deterministically:
    - the storyboard has its film's visual notes (a whole-board problem: the notes come before the shots)
    - every script line is shown by a shot, in the script's order, using only the script's line ids
    - each shot fits the look's video model's `min_clip_s`/`max_clip_s` in `models.yaml`; visuals v0 (#26) makes
      every shot a clip on that model, until the cost router (#45) routes tiers
    - the shots add up to the script's estimated narration length within `duration_tolerance` (15%); the
      narration stage (#25) fits shots to the real audio later
    - each keyframe `prompt` runs at most `max_prompt_words` (90) words; the look's lead-in, the style and the
      exclusions are added later and don't count
    - no `prompt` opens with the look's lead-in, which code adds in front of it
    - every name in a shot's `subjects` is one of the visual notes' subjects (#158)

    Each problem names the scene to fix and how. A problem of the whole storyboard (its length, missing notes, or
    lines out of order, which may move lines between scenes) names none. Scores: `line_coverage`,
    `shots_within_clip_limits`, `duration_ratio`.
  - **retry** (L3, `max_attempts: 2`): only the scenes with problems are rewritten (`scenes.v12`) and spliced back
    by id.
    - A problem of the whole storyboard rewrites all of it.
    - A new shot whose id a kept scene already has is renumbered to the next free `sh<N>`.
    - If the new scenes still don't fit (the narration out of order), the same attempt rewrites the whole
      storyboard instead.
- **Keyframes** (`stages/keyframes.py`, `stages/stills.py`, `stages/shot_prompts.py`), no prompt template, between the storyboard
  and narration ([ADR 0032](adr/0032-named-looks-a-keyframes-stage-and-stop-after.md)):
  - one still per storyboard shot on the look's `image_model`, at 1920×1080, carrying the look's reference
    images (resolved against the brand folder, and refused before any call if one is missing)
  - the prompt: the look's lead-in, the shot's prompt, its atmosphere, the film's style and its "Must not
    appear" list: the shot's exclusions, then the look's own `avoid` (brand bible 2.1, #157), which for the
    painterly look rules out a photograph
  - stills fan out behind the provider's semaphore, one request per distinct still; the media go to the runner
    as `images/kf-<shot>-<sha8>.<png|jpg|webp>`
  - **subject references** (#158, [ADR 0035](adr/0035-recurring-subjects-get-a-reference-still.md); #172,
    [ADR 0037](adr/0037-subject-references-only-for-living-beings-whose-identity-drifts.md)): when the look's
    image model takes references, a subject whose note sets `reference` (a person or animal) and that two or
    more shots list in `subjects` (`recurring_subjects`) first gets one reference still. A saved 2.2
    storyboard upgrades with `reference: true` on every note, so it keeps the references it had. Code builds its prompt from the note (`shot_prompts.reference_prompt`: the
    lead-in, the subject and its appearance, the subject once, whole and alone in a three-quarter view against
    a plain backdrop, the film's style, and a "Must not appear" of copies of it, the note's pitfalls, then the look's `avoid`), as `images/ref-<subject>-<sha8>.<ext>`. Every shot that lists the subject then
    sends it after the look's references, and its prompt adds "Keep <subject> identical to `@image_n`: …", then
    "Show only as much of <subject> as this shot describes, and nothing more of <subject> anywhere else in the
    frame" (#168). Without it, a shot of only a hand once drew the whole person standing behind it too. When the
    model's `max_images` leaves no room, the subjects that fit are sent, in notes order. The references are saved in
    the Keyframes artifact (1.1 `references`), so `br retake` and visuals retries send the same ones. Older 1.0
    keyframes and 2.1 storyboards upgrade on read with none. The dry run prices them like any still.
  - **gate:** the schema, and a still for every storyboard shot in order (keyframe QC is #124). Score:
    `shots_with_a_still`
  - **retry** (L2, `max_attempts: 2`): every shot again, with the attempt number as its seed
- **Narration v0** (`stages/narration.py`, `stages/retime.py`), no prompt:
  - speaks the hook and each chapter as one track, one after another, in the brand's primary voice
    (`elevenlabs_tts`, the voice's settings), then aligns it (`elevenlabs_align`)
  - `assign_lines` gives each aligned word its script line by finding the words in the lines' text in order
    (ignoring case), so the aligner's word splitting doesn't matter
  - measures each track's peak (`media/audio.py`: `peak_dbfs` reads PCM WAV samples with the standard library)
  - the media go to the runner in a `Made`, named `audio/narration-<part>-<sha8>.wav`, with each track's
    alignment and the combined one as derived files, `audio/align-<part>-<sha8>.json` and
    `audio/align-full-<sha8>.json` ([ADR 0023](adr/0023-narration-writes-alignment-files-handed-to-the-runner.md))
  - **retime** (pure): a piecewise-linear warp of the storyboard's planned timeline onto the real one. Each shot
    that starts a new line is pinned to when that line is first heard; shots between two pins share the time in
    their planned proportions; the first shot starts at 0 s and the last ends with the narration. A pin that
    would run backwards (a line heard out of order) is dropped.
  - **gate:** `find_problems` checks, deterministically:
    - no track clips: every sample peak stays `min_headroom_db` (1 dB) below full scale (true peak, which
      can read higher, is left to the loudness and QC checks)
    - the narration's length is within `duration_tolerance` (5%) of the storyboard's
    - the fitted shots are the storyboard's, in order

    Scores: `headroom_db`, `duration_ratio`, and `alignment_loss` (the worst track's; recorded, not gated until
    real runs show what a good loss is).
  - **retry** (L3, `max_attempts: 2`), from the previous attempt's narration: a length off the storyboard
    re-synthesizes every track at its speed × (narration ÷ storyboard), within the voice's 0.7–1.2; a clipped
    track is taken again with the attempt number as its `seed` (`SpeechRequest.seed`, sent to ElevenLabs only
    when set). Unchanged takes repeat their request, so the cache answers them.
- **Visuals v0** (`stages/visuals.py`, `stages/visual_checks.py`, `stages/fanout.py`), no prompt template:
  - every fitted shot (the narration's `shots`, joined to the storyboard's and to its saved still by id) is an
    image-to-video clip on the look's `video_model` until tiers arrive (M7)
  - clips start from the stills the keyframes stage saved, so a first attempt makes no image call (the shot's
    `motion`, its camera move and its "Must not appear" list; not the scene again, which let the video model
    invent motion, #123). A clip is asked for the fitted length plus a 0.5 s crossfade handle (ADR 0009), in
    whole seconds within the model's `min_clip_s`/`max_clip_s` (3–30 s on Kling 4.0)
  - **fan-out** ([ADR 0021](adr/0021-provider-concurrency-in-the-registry-and-fan-outs-send-each-request-once.md)): each phase runs in a `TaskGroup` behind the provider's semaphore (`models.yaml`
    `max_concurrent`, shared by image and video since both are Higgsfield). `fan_out` sends each distinct
    request once and hands every shot that asked for it the same result, so identical shots make one submit
    and pay once (the race #14 found in `CallPipeline.run_job`)
  - `run` reads each clip's spec with FFprobe (`probe_clip`) into the artifact; the clips go to the runner in a
    `Made`, as `video/<shot>-<sha8>.mp4` (with a retry's new still, `images/kf-<shot>-<sha8>.<ext>`)
  - **gate** (`find_problems`): every fitted shot has a clip, in order; each clip is 16:9 within
    `aspect_tolerance`, at least `min_height` (1080p, the master's and the clip model's) and `min_fps`–`max_fps` (23.9–60), and at
    least as long as its shot is on screen. A shot longer than the model's longest clip **escalates**, since no
    retry can make a longer clip: split it in the storyboard. `inputs()` refuses such a shot first (anything longer
    than the longest whole-second clip), before any call is paid for, so the gate's check is a backstop only.
    Score: `clips_within_spec`.
  - **retry** (L2, `max_attempts: 2`): only the shots with problems are made again, from a new still on the look's
    image model, seeded with the saved still's seed plus the attempt number so it never asks for the saved still
    again (`retake_seed`) (Higgsfield's video endpoints take no seed, so a new
    clip needs a new still; a seedless image model hashes it as the take, ADR 0027).
    A clip that came back shorter than its shot is asked for a second more, within the longest clip. The other
    shots keep their entries and files from `previous_media`, with no provider call.
  - when every failure in a fan-out is a typed error (a budget pause, a provider failure, FFprobe missing), the
    first is raised alone, not inside the TaskGroup's `ExceptionGroup`, so `br run` reports it as
    `br: <message>`. A failure that isn't typed (a bug) raises the whole group, so it's never hidden.
- **Music v0** (`stages/music.py`, `prompts/music/bed.v1.md`):
  - one instrumental bed under the whole narration on `elevenlabs_music`, asked for the narration's length plus a
    2 s tail for the fade, rounded up to a tenth within the model's `min_clip_s`/`max_clip_s` (3–300 s).
    `inputs()` refuses a narration longer than the longest bed before any call (chapter beds arrive in M8)
  - the prompt (`bed.v1`) asks for a documentary underscore under a narrator, without vocals, lead melody or
    drums, at a `level`: steady, or softer or louder on a retry
  - `run` measures the bed's loudness with FFmpeg (`measure_loudness`) and copies the media's licence terms into
    the artifact; the file goes to the runner as `audio/music-bed-<sha8>.wav`
  - **gate** (`find_problems`): the first bed starts at 0 s and the last ends no earlier than the narration;
    integrated loudness within `min_lufs`–`max_lufs` (-30 to -8 LUFS, before ducking and the master's
    normalization); terms present with `commercial_ok`. Those terms are what the runner records as the bed's
    `licences` row. Missing terms pass only `offline` (a fake's bed), and a licence problem **escalates**, since
    a new take from the same provider brings the same terms
    ([ADR 0022](adr/0022-music-gate-checks-the-beds-terms-and-lets-fakes-through-offline.md)). Scores:
    `coverage_ratio`, `integrated_lufs`, `true_peak_dbtp`, `licensed`.
  - **retry** (L3, `max_attempts: 2`): a short bed is asked for again longer, by what it lacked plus the tail; a bed
    out of range is asked to sit softer or louder (a new prompt, so the cache doesn't answer with the same file).
    Otherwise the take repeats its level.
- **Edit plan** (`stages/edit_plan.py`, `stages/edit_compile.py`, `stages/edit_checks.py`), no model (red line 7):
  - `compile_edit_plan` is pure: the same inputs make the same plan byte for byte (golden test against
    `tests/fixtures/edit_plan/rings.edit_plan.json`, compiled from artifacts the fake stages made)
  - **picture**: one clip per fitted shot, at the narration's `at_s`, `motion: static` (the clip carries its camera
    move). Transitions sit on the cut (ADR 0009): a 0.5 s crossfade where the storyboard changes scene, a straight
    cut within a scene, and a 1 s dip to black at the end. A crossfade's incoming clip starts 0.25 s into its
    source. Where either clip lacks the source for a crossfade (visuals leaves a 0.5 s handle), the cut stays
    straight. A clip too short for its shot is a `StageInputError`.
  - **sound**: each narration track with its alignment file; each music bed trimmed to the film and ducked 12 dB;
    no SFX yet
  - **titles** wait for #49, but captions are set: the whole narration's alignment as source, an SRT sidecar,
    not burned in
  - **chapters**: "Intro" at 0 s, then each script chapter where its track starts. One export: the full 16:9
    master, 1920×1080 at 24 fps (the clip models' rate, [ADR 0028](adr/0028-master-at-24-fps-the-clip-models-rate.md))
  - the brand's LUT is recorded relative to the repository root with its hash (`lut_file`; a LUT outside the
    repository or missing is a `StageInputError`), with the brand bible's loudness target
  - **gate 10** (L3, `max_attempts: 1`) re-checks the schema; every file the plan names exists with its hash (the
    clips, narration audio and alignments and music in the production folder, the LUT in the repository); and
    each crossfade's outgoing clip has half the crossfade of source after `out_s`, against the length visuals
    measured. Any problem raises `EditPlanError` naming the file or clip, and the run stops: it's a bug.
- **Assembly v0** (`stages/assembly.py`, stage 11, #29) renders the plan's master with the FFmpeg editor
  ([below](#edit-plan-contract-and-editing-adapters)):
  - `run` builds the plan in the stage's scratch folder and renders the full 16:9 export (VideoToolbox, then
    libx264). It names the file by its hash (`renders/master-<sha8>.mp4`) and reads it back with FFprobe
    (`media/video.probe_render`: picture size, frame rate, codec, sound codec and rate, length) into a `Render`
    artifact (`renders/render.v<N>.json`). The file goes to the runner in `Made.moves`, so nothing reaches
    `renders/` before the gate passes.
  - **gate 11** (L2, `max_attempts: 2`) re-checks the schema, then compares the measurement with the plan: the same
    frame size, the frame rate within `max_fps_drift` (0.01), and the picture's and the sound's lengths each within
    `max_duration_drift_s` (0.1 s). Each track is checked on its own: the sound is always cut to the plan, so the
    file's length would hide a short picture.
    A retry renders with the encoder after the one that failed. With none left, `RenderError` stops the run.
  - Integrated loudness (#50) and caption drift (#49) join gate 11 later.
  - `br run` prints the master's path after the stage list.
- **The packaged samples form one coherent production** (the script's four lines, a storyboard covering them in
  13 s). The offline run passes every gate; narration on its retry, since the fake voice reads the 27 words in
  10.8 s at speed 1.0 and in 13.0 s at the corrected 0.831 (the fake honours `speed`), which exercises the retry
  path end to end.
- **`tests/e2e/test_offline_run.py`** runs `br run --offline` on Postgres with the shipped config, and grows
  with each stage M3 adds. It probes the rendered master against the plan with FFprobe.

## Edit plan contract and editing adapters

`edit_plan.json` is the single contract between the pipeline and any editor. It's generated *deterministically* by code from the storyboard, the narration timestamps and the selected assets. No LLM writes it directly, so it is always valid and reproducible. A JSON Schema (`schemas/edit_plan.v1.json`) is exported from the Pydantic model and checked at gate 10.

The v1 contract (`brstudio/contracts/edit_plan.py`, abridged; the full example is
`brstudio/contracts/samples/edit_plan.json`):

```json
{
  "schema_version": "1.0",
  "production": {"slug": "earth-rings", "title": "What If Earth Had Rings Like Saturn?", "fps": 30.0,
                 "resolution": {"width": 1920, "height": 1080}},
  "brand": {"lut": {"path": "brand/br_cinematic.cube", "sha256": "…"}, "loudness_lufs": -14.0},
  "tracks": {
    "v1": [{"id": "sh1", "asset": {"path": "video/sh1_v2.mp4", "sha256": "…"}, "in_s": 0.0, "out_s": 4.2,
            "at_s": 0.0, "motion": "push_in", "transition_out": {"type": "crossfade", "duration_s": 0.5}}],
    "a1_narration": [{"asset": {"path": "audio/ch01.wav", "sha256": "…"}, "at_s": 0.5, "duration_s": 13.0,
                      "alignment": {"path": "audio/ch01.align.json", "sha256": "…"}}],
    "a2_music": [{"asset": {"path": "audio/music_m1.wav", "sha256": "…"}, "at_s": 0.0, "duration_s": 14.0,
                  "duck_db": -12.0}],
    "a3_sfx": [],
    "t1_titles": [{"text": "Chapter 1 — The Day the Sky Changed", "at_s": 4.2, "duration_s": 3.0,
                   "style": "chapter"}]
  },
  "captions": {"source": {"path": "audio/full.align.json", "sha256": "…"}, "burn_in": false, "sidecar": "srt"},
  "chapters": [{"at_s": 0.0, "title": "Intro"}, {"at_s": 4.2, "title": "The Day the Sky Changed"}],
  "exports": [{"name": "master", "aspect": "16:9", "from_s": null, "to_s": null, "reframe": null},
              {"name": "short_01", "aspect": "9:16", "from_s": 2.0, "to_s": 12.0, "reframe": "subject_track"}]
}
```

Compared with the first sketch in the plan:
- Names are snake_case with `_s` units, like every other contract.
- Every file reference carries its hash.
- Music always ducks under narration (`duck_db`, or null for none).
- Codec and container are the adapter's choice, not the plan's.

Every editor implements the same small interface (`brstudio/editors/base.py`):

```python
class EditorAdapter(Protocol):
    @property
    def name(self) -> str: ...
    def capabilities(self) -> frozenset[Capability]: ...   # e.g. CROSSFADE, LUT, TITLES, REFRAME
    def build(self, plan: EditPlan, workdir: Path) -> BuildResult: ...   # project or filtergraph
    async def render(self, build: BuildResult, export: Export) -> RenderedExport: ...   # file and encoder
```

`render` is async because it waits on a subprocess. An editor doesn't measure its output: editors sit beside
`media` and don't import it, so the caller reads the file with FFprobe
([ADR 0024](adr/0024-renders-reach-the-library-through-a-runner-scratch-folder.md)).

**FFmpegAdapter v0** (`editors/ffmpeg/`, #29):
- `graph.py` builds a filtergraph as data (chains of filters between labelled pads) and renders it to text:
  numbers to at most six decimals, and values the graph syntax would split are quoted.
- `plan_graph.py` turns a plan into one graph. It's pure, and a snapshot test pins the rings fixture's graph
  (`tests/fixtures/editors/rings.filtergraph.txt`; refresh with `pytest --update-snapshots` and review the diff).
  - Times become frames on the master's timeline (`round(t * fps)`), and clips are trimmed by frame, so rounding
    never accumulates and the film is exactly the plan's whole frames.
  - Each clip is conformed to the master: frame rate, letterboxed size, square pixels, yuv420p and FFmpeg's default
    timebase, which `xfade` after a `concat` needs.
  - Crossfades extend both clips into their handles and start `xfade` half the crossfade before the cut (ADR 0009).
    The half is rounded down to whole frames, so a 0.5 s crossfade at 24 fps is 6 frames each side, within the
    0.25 s handle the plan promises.
    Straight cuts use `concat`. A dip to black fades each clip half the dip within its own frames, and the final dip
    fades the last clip over its whole length.
  - Narration and music are resampled to 48 kHz stereo, trimmed, delayed to their place by the sample and mixed at
    unity. Until #50, music plays at a constant `duck_db`. The mix is padded or cut to the film's length.
- `adapter.py` refuses a plan that needs camera moves, SFX, titles or burned-in captions, and any export but the
  full 16:9 film. It logs what it leaves out: the LUT, loudness and ducking (#50), and the SRT sidecar (#49).
  - It renders with `-filter_complex_script`, trying `h264_videotoolbox` then `libx264`, with AAC 48 kHz stereo and
    `+faststart`. It writes under a temporary name and renames the file when FFmpeg exits cleanly.
  - The command runner is injected, so tests can fail an encoder without FFmpeg.

| Adapter | When | How it works | Trade-off |
| --- | --- | --- | --- |
| **FFmpegAdapter** | Phase 1, always available | Compiles the plan into one filtergraph (`xfade`, `zoompan`, LUT, `sidechaincompress` ducking, `loudnorm`). | Fully unattended and deterministic, but no editable project. |
| **TimelineExportAdapter** | Phase 2 | Writes the plan as OpenTimelineIO, then exports FCP XML that Premiere can import. | Gives a human an editable Premiere project without live automation. |
| **PremiereMCPAdapter** | Phase 2, if the spike passes | A Claude agent (via the Claude Agent SDK) gets the plan plus a community Premiere MCP server, builds the sequence from a brand template project, and exports through Media Encoder. FFprobe validates the output. | Pro finishing and editable results, but the most fragile. Runs on a project *copy* and falls back to FFmpeg on any failure. |

**Premiere spike scorecard (Phase 1).** Feed each candidate MCP server the same one-minute test plan: 12 shots, narration, music, 2 transitions, chapter titles, captions, LUT and export. Score it on six points:

1. Operations that succeed without manual clicks.
2. A full run with no modal dialogs (unattended).
3. Project saves and reopens identically.
4. Render completes through Media Encoder.
5. Two runs produce the same timeline.
6. Wall-clock time.

Pass mark: all six on 3 consecutive runs. Otherwise Premiere stays as the import-only finishing tool and FFmpeg remains the main renderer.
