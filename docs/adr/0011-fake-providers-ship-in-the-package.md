# 0011. Fake providers ship inside the package

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #15

## Context

The plan's "Testing without burning money" section put fake providers in `tests/`, returning fixtures from
`tests/fixtures/`. Every later issue also has to prove the app still runs end to end without network or spend. That
means `br run … --offline`, from the terminal, on a fresh clone, and on CI. The `br` command imports `brstudio`, and
`tests/` isn't part of the package, so fakes that live only in `tests/` can't serve an offline `br run`. The fakes'
structured output comes from the contract samples, so those samples have to ship as well.

## Options considered

1. **Fakes in `brstudio/providers/fakes/`, and valid contract samples in `brstudio/contracts/samples/`.**
   - Pros:
     - `br --offline` and `BR_OFFLINE=1` work from any install.
     - Tests and offline runs use the same fakes.
     - Each sample has one source of truth, shared by contract tests, docs and fakes.
   - Cons: the wheel carries test-only code and about 20 KB of JSON. The fakes need FFmpeg at run time, which the
     real pipeline needs anyway.
2. **Fakes in `tests/fakes/`, loaded by the CLI from `tests/` when offline.**
   - Pros: the package stays smaller.
   - Cons: an installed package can't run offline, and the CLI would import from outside the package by path, which
     is fragile and breaks the import rules.
3. **Both: fakes in the package, plus copies of the samples in `tests/fixtures/` kept in sync by a test.**
   - Pros: tests keep their old paths.
   - Cons: two copies of every sample and an extra drift test.

## Decision

The user chose option 1 on 29 Nov 2026. In #15 they also chose to move the valid samples rather than copy them.

- `brstudio/providers/fakes/` has one deterministic fake per capability protocol:
  - Text and critic fakes return the packaged samples. The critic passes gates by default.
  - Media fakes make real files with FFmpeg lavfi: 48 kHz WAV audio, PNG stills, and 1920×1080 30 fps `mpeg4` video.
    `mpeg4` because every FFmpeg build has it.
- `build_providers(settings)` returns the fakes in offline mode and never constructs a real adapter. Real adapters
  call `require_online()` in their constructors.
- Test-only helpers that aren't providers stay in `tests/fakes/`: the clock, the in-memory ledger and the keyring.

## Consequences

- Good:
  - Offline runs produce real, probe-able media for $0, so every later issue can run the pipeline in CI.
  - Fakes cost $0 and never write the response cache, so a live run is never served a fake answer.
  - Fake media carries no licence, so the publish gate can refuse it.
- Bad / accepted costs:
  - The wheel includes the fakes and the samples.
  - Fake output is generic: samples about Earth's rings and test patterns. A stage that needs consistent outputs
    across artifacts, such as a storyboard whose shots match the script's line ids, depends on the samples
    agreeing with one another. #30's offline end-to-end run owns that.
- Revisit when: the package is distributed beyond this machine and its size matters. Then split the fakes into an
  optional extra.
