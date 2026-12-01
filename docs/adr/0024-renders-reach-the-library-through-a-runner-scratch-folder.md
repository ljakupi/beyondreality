# 0024. Renders reach the library through a scratch folder the runner owns

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #29

## Context

Stage 11 (assembly) renders the edit plan to an MP4 master: tens or hundreds of megabytes, which FFmpeg writes to
disk. The rules say three things about it:
- A stage never writes to the library. The runner saves what it makes (ADR 0020).
- Every render is validated with FFprobe before it's reported as done.
- Renders are written to a temporary path and renamed atomically into `library/NNNN-<slug>/renders/` once
  validated (`.claude/rules/media.md`).

The two ways a stage could hand the runner a file don't fit. `NamedMedia` covers provider media in the cache's blob
store, with an `assets` row and a licence. `DerivedFile` holds the bytes in memory, which is fine for a small
alignment JSON (ADR 0023) but not for a video. Gate 11 also has to read the file before the runner places it.

A second constraint: import-linter keeps `providers`, `media` and `editors` as independent siblings, so the FFmpeg
editor can't call `media.probe_render` to check its own output.

## Options considered

1. **A scratch folder per stage, and `Made.moves`.**
   - The runner creates a folder under `library/.scratch/` for each stage it runs and passes it in
     `StageContext.scratch`. It removes the folder once the stage is saved or fails.
   - The stage renders there, at the library-relative name the file will take (`renders/master-<sha8>.mp4`), and
     lists it as a `ScratchFile` (name and SHA-256) in `Made.moves`. The gate reads it in place.
   - On save, `store/derived.place_scratch` checks the hash, then renames the file into the production folder. It
     never replaces other bytes. Like derived files, it gets no `assets` row: the `Render` artifact names it by
     path and hash.
   - Pros: nothing appears in `renders/` before gate 11 passes. The folder is on the library's disk, so the
     rename is atomic (with a copy fallback across disks). Stages still don't write to the library.
   - Cons: one more field on `Made`, `Attempt` and `StageContext`. A crash between the rename and the database
     commit leaves an orphaned, hash-named render, which the next run ignores (it renders under its own hash).
2. **The stage writes straight into `renders/`.**
   - Pros: the simplest code.
   - Cons: it breaks ADR 0020's rule. A failed gate or a crash leaves a render in the production folder that no
     artifact names.
3. **Treat the render as provider media (blob store and an `assets` row).**
   - Cons: FFmpeg isn't a provider. It would need a fake ledger entry, a licence and a request hash for something
     our own code made.

For measuring the file, the choices were to let `editors` import `media` (changing the layer rule) or to keep the
adapter to building and rendering, with the stage measuring the file. The stage approach matches how music already
measures its bed's loudness in `run`.

## Decision

We choose option 1. The FFmpeg editor builds and renders, and checks only that FFmpeg exited cleanly and wrote a
non-empty file. The assembly stage reads the file with FFprobe in `run` into `Render.spec`, and gate 11 compares
that with the plan before the runner moves the file. The layer rule stays as it is.

## Consequences

- Good: stage 11 follows the same `run` → gate → runner-saves shape as every other stage. A failed render leaves
  only a scratch folder, which the runner removes.
- Good: `Made.moves` works for any later stage that renders a file, such as shorts (M10) or review proxies (M9).
- Bad / accepted costs: the "validated with FFprobe before it is reported as done" rule is met by the stage and
  gate, not by the editor. An editor used outside a stage has to be measured by its caller.
- Bad / accepted costs: a hard kill mid-stage can leave a folder in `library/.scratch/`. It's safe to delete, and
  nothing cleans it up yet.
- Revisit when: an editor needs to measure its own output (for example, the Premiere adapter's fallback to FFmpeg
  on a bad render). At that point, consider letting `editors` import `media`.
