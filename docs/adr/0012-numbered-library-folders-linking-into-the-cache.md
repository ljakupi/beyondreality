# 0012. Numbered library folders that link into the shared cache

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #98

## Context

The plan put each production in `library/<slug>/`, and every generated file goes into the content-addressed cache
`library/_cache/blobs/<h[:2]>/<h>` (#13). The cache is what makes a rerun cost $0, and it stores identical files once.
Blobs have no names or extensions, though, so you can't browse or open them. Plain slug folders also give no sense of
order. The user wants one folder per video under `library/`, numbered so the folders sort oldest first.

## Options considered

1. **`library/NNNN-<slug>/`, with readable names hard-linked to the cache blobs.**
   - Pros:
     - The folders sort in order, and the number doubles as the video's number.
     - Files have names and extensions, so you can open them.
     - The links take no extra disk space, and the cache keeps working for reruns.
   - Cons: hard links only work within one filesystem, so a library on another disk falls back to copies.
2. **The same folders with real copies of each file.**
   - Pros: a folder can be moved or archived on its own.
   - Cons: every file is stored twice.
3. **Folders only, with no shared cache.**
   - Cons: a rerun can't be served from the cache. That breaks the "rerun costs $0" guarantee that M3 and M5 test.
4. **Dates instead of numbers** (`2026-11-30-<slug>` or `20261130-0001-<slug>`).
   - Cons: two videos made on the same day sort by name, and the full form is long.

## Decision

The user chose option 1 with `NNNN-<slug>` naming.

- `brstudio/library.py:create_numbered_folder()` picks one more than the highest number already in use, counted
  across all slugs. It does this under an exclusive lock, so runs started at the same time never share a number.
- `link_into()` hard-links a blob under a readable name, and copies it across disks.
- `ResponseCache` keeps an intact existing blob in place instead of replacing it, so links stay shared when the same
  bytes are stored again.
- Demo runs (`br demo`) use their own sequence, `library/_demos/NNNN-offline-demo/`, so they never take a video
  number.
- #22 applies this to productions: `library/NNNN-<slug>/{research,script,…,renders,publish}/`.

## Consequences

- Good:
  - Every video has a browsable folder.
  - Disk use stays one copy per unique file.
  - Reruns still cost nothing.
- Bad / accepted costs:
  - The number comes from the folder, not from the database. #22 has to keep the folder number and the production
    row in step, for example by storing the folder name on the row.
  - Hard links share bytes, so editing a linked file in place would also change the cached blob. Blobs are stored
    read-only (0444) to prevent that. You can still delete them, and a tool that writes a new file and renames it
    into place is unaffected.
  - Repairing a damaged blob writes a new file. Folders that linked the damaged copy keep the damaged bytes.
  - Deleting a video folder doesn't free disk space while the blob is still in `_cache`.
- Revisit when: the library moves to external storage. Archiving a production should then copy its files out.
