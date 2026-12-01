# 0018. Production records: the folder number on the row, versioned artifact files, and a store layer

- Status: Accepted
- Date: 2026-12-01
- Issue / PR: #22

## Context

[ADR 0012](0012-numbered-library-folders-linking-into-the-cache.md) numbers production folders
(`library/NNNN-<slug>/`) from the disk, and leaves it to #22 to keep that number and the production row in
step. #22 also adds the `artifacts` and `assets` tables, an `ArtifactStore` and an `AssetStore`. These
stores need the database, the library folders, the contracts, and the provider types (`GeneratedMedia`,
`LicenceRecorder`), so where they sit in the layers matters too.

## Options considered

1. **Where the folder lives on the row.**
   - a. `productions.folder_number` (unique integer). The folder name is `f"{n:04d}-{slug}"`.
     - Pros: the number doubles as the video's number, and it can be queried and compared.
     - Cons: the name is derived, so it relies on the `NNNN-<slug>` format staying the same.
   - b. `productions.folder` (the full name, as unique text).
     - Pros: no derivation.
     - Cons: repeats the slug, and the number has to be parsed back out of the text.
2. **Where the next number comes from.**
   - a. The disk only (ADR 0012).
     - Cons: deleting the newest folder would hand its number out again while a row still holds it.
   - b. The higher of the disk and `max(productions.folder_number)`, worked out under the folder lock.
3. **Artifact files.**
   - a. One file per kind that each save overwrites.
     - Cons: a rewrite loses the version a gate judged.
   - b. One file per version, `<subfolder>/<kind>.v<N>.json`, with a row each.
4. **Where the stores live.**
   - a. A `brstudio/library/` package.
     - Cons: the `guard-files` hook blocks every `*/library/*` path (it protects generated media), and
       that includes the package.
   - b. A new `brstudio/store/` package. `library.py` keeps the folder helpers.

## Decision

1a, 2b, 3b and 4b.

- `productions.folder_number` is a nullable, unique integer above 0. It's null for productions with no
  folder, such as live smoke runs. `store/productions.py:production_folder()` derives the folder from it.
- `create_production()` computes the number as one above both the highest folder on disk and the highest
  number in the database. It creates the folder first, then writes the idea and production rows and commits.
  If the commit fails, it removes the folder.
- `ArtifactStore.save()` locks the production row, takes the next version for that kind, writes the file
  atomically and adds the row. The caller commits. Each kind maps to one production subfolder, and kinds that
  aren't production artifacts (`gate_result`, `asset_ref`, `brand_bible`) are refused.
- `brstudio/store/` sits between `stages` and `providers` in the import-linter layers. It may import
  `providers`, and `providers`, `media` and `editors` never import it.

## Consequences

- Good:
  - `br status` and resume find a production's folder from its slug alone.
  - Deleting a folder never reuses a number.
  - Every artifact version a gate saw is kept, along with its SHA-256, so a reader can check it before use.
- Bad / accepted costs:
  - Creating the folder and committing the rows can't be one atomic step. A crash between them leaves an empty
    numbered folder, and that number is skipped from then on.
  - An artifact file written by a save whose transaction then rolled back stays on disk until the next save of
    that version overwrites it.
  - Likewise, an asset link made by a `register()` whose transaction then rolled back stays in the folder.
    Registering the same bytes at that name again reuses it, as a rerun served from the cache does. Different
    bytes at that name are refused until someone removes the link by hand.
  - If a commit fails ambiguously (the connection drops after the server committed), `create_production()`
    removes the folder even though the row survives. `br status` then shows a folder that doesn't exist.
  - Old artifact versions pile up in the folder. They're small JSON files.
- Revisit when: the library moves to external storage (ADR 0012), or more than one machine creates productions.
