# 0023. Narration writes its alignments as files, handed to the runner as derived files

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #28

## Context

The edit plan (`EditPlan` 1.0, ADR 0009) names files by path and hash. Two of them are alignment files: one per
narration clip (`a1_narration[].alignment`), and one for the whole narration (`captions.source`), which captions
(#49) turn into an SRT. Gate 10 must check that every file the plan names exists with its hash.

Until now no alignment file existed. The narration artifact (stage 7) held each track's `Alignment` inline. Stages
also had no way to put a file into the library that no provider made: media goes through the cache's blob store
and `AssetStore`, as an `assets` row with its licence (ADR 0020).

## Options considered

1. **Narration writes the files, and the runner places them.**
   - A stage may return `DerivedFile`s (a library name and bytes) in its `Made`. The runner writes them into the
     production folder when it saves the artifact (`store/derived.place_derived`): atomically, inside a production
     subfolder, never replacing other bytes, and with no `assets` row.
   - Narration 1.1 names the files in a nullable `alignment_file` on each track and on the narration.
   - Pros: the alignment is narration's product (stage table row 7), so the file sits with the artifact that made
     it. Gate 10 checks every file the same way, on disk.
   - Cons: it changes a merged stage and bumps its contract. A narration saved as 1.0 no longer loads (versions
     are one-value literals, ADR 0008), so such a production needs a new slug.
2. **The edit plan stage writes the files.**
   - Pros: narration is untouched.
   - Cons: gate 10 runs before the runner writes anything, so it would have to recompute these files' hashes
     instead of reading them. The files would also belong to an artifact that didn't make them.
3. **Point the alignment refs at `audio/narration.v1.json`.**
   - Pros: no new files.
   - Cons: that file is a `Narration`, not the `Alignment` the contract describes, so captions would have to parse
     another contract. Stages also don't know their upstream artifacts' paths.

## Decision

We choose option 1, which the user picked in the #28 plan. Files are named
`audio/align-<track>-<sha8>.json` and `audio/align-full-<sha8>.json`, so a changed alignment gets a new name and
never overwrites one an older artifact names.

Gate 10 treats any problem as a bug: it raises `EditPlanError` instead of retrying (stage table: "fail loudly").

## Consequences

- Good:
  - Every file an edit plan names is a real file with a recorded hash, checked the same way.
  - Captions (#49) read a plain `Alignment`.
  - Any stage can now derive files (an SRT, say) without inventing a store.
- Bad / accepted costs:
  - Derived files have no database row, so the only record of one is the artifact that names it.
  - They're written just before the save transaction, so a failed save can leave one behind. A later save of the
    same bytes accepts it, and other bytes under that name are refused.
  - Productions with a 1.0 narration have to be run again under a new slug.
- Revisit when: derived files need their own lifecycle (cleanup, re-derivation), or one grows large enough to
  belong in the content-addressed cache.
