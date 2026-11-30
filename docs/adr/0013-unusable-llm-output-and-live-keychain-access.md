# 0013. Unusable LLM output is a failed, uncached call; live tests read the Keychain explicitly

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #16

## Context

The OpenAI adapter (#16) is the first real adapter, and it forces two decisions.

1. **Structured output can come back unusable.** The model may answer with JSON that fails the contract's
   validation, refuse, or stop at `max_output_tokens`. OpenAI still charges for the tokens. The providers rule says
   a validation failure is "a retryable gate failure, not a crash", but the call pipeline caches every successful
   response by request hash. If the bad answer were cached, asking again with the same request would replay it for
   free, forever.
2. **The live smoke test needs the real key.** `tests/conftest.py` installs an in-memory keyring for every test and
   fails any test that leaves a real backend active (red line 2). A live test can't install the Keychain without
   tripping that guard, and keys never go in environment variables or files.

## Options considered

For unusable output:

1. **Return it and let the stage validate.** Simple, but the pipeline has already cached it and recorded a success,
   so a retry is served the same bad answer, and the ledger calls a useless answer a success.
2. **Validate after the pipeline and delete the cache entry.** The cost is right, but the ledger row still says
   `succeeded`, and there's a window in which another reader can see the bad entry.
3. **Validate inside the call the pipeline runs, and raise.** The pipeline records the call as `failed` at the cost
   the provider reported, and never writes the cache.

For the live key:

1. **A `BR_OPENAI_API_KEY`-style variable for live runs.** It breaks red line 2.
2. **Install the Keychain as keyring's active backend in live tests.** The guard fails them, and loosening the guard
   weakens it for every test.
3. **Hand `SecretStore` an explicitly loaded Keychain backend in a `live`-only fixture.** keyring's active backend
   stays the fake, so the guard is untouched.

## Decision

- **Unusable output, option 3.** The adapter parses, costs and validates the answer inside the pipeline call. If
  it's unusable, the adapter raises `ModelOutputError` (a `ProviderResponseError`, `retryable`), carrying the
  reported `cost_usd` and the `problems`. The ledger row is `failed` at that cost, nothing is cached, and the stage
  treats the error as a gate failure and retries with the problems as feedback. A cache hit is validated again, so
  even an entry from older code can't slip through unchecked.
- **Live key, option 3.** The `live_secrets` fixture (`tests/conftest.py`) loads `keyring.backends.macOS.Keyring`
  by name and wraps it in a `SecretStore`. It fails any test that isn't marked `live`.

## Consequences

- Good: a retry always pays for a fresh answer instead of replaying a bad one. The ledger is honest about money spent
  on unusable output. No key ever leaves the Keychain, and the fake-keyring guard still covers every non-live test.
- Bad / accepted costs:
  - A failed structured call costs money and a retry costs it again. Stages cap retries through their gate budgets.
  - Live tests only work on macOS. That's the only platform the app supports.
- Revisit when: a provider bills differently for invalid output (for example, refunds it), or the app runs on a
  platform without the macOS Keychain.
