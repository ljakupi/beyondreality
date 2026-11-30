---
paths:
  - "brstudio/providers/**"
  - "tests/providers/**"
---
# Provider adapters

Every external AI or platform call lives here. Use `/new-provider` for a new one.

- One module (or package) per vendor: `openai`, `anthropic`, `elevenlabs`, `higgsfield`. Each implements the shared protocol in `providers/base.py`.
- **Call path, in order:** compute `request_hash` (canonical JSON of provider, model, params and input hashes) → cache lookup in `library/_cache/` → budget pre-check (estimated cost vs. remaining budget) → call with retries → record a `provider_calls` row (cost, latency, status) → write the cache → return a typed result.
- Run every call through `CallPipeline` (`pipeline.py`): `run()` for request-response, `run_job()` for submit-then-poll. Send HTTP through `RetryingSender` (`retry.py`), and implement the capability protocols in `base.py`. Budget reservations: ADR 0010.
- Retries: exponential backoff with jitter on 429/5xx/timeouts only, capped attempts, honouring `Retry-After`. Never retry 4xx validation errors.
- Async jobs (Higgsfield, some ElevenLabs endpoints): submit, then poll with backoff and an overall deadline. Persist the job ID before polling so `br resume` can pick it up.
- Model IDs, per-unit prices and clip-length limits come from `brstudio/config/models.yaml`. The adapter computes cost from the provider's reported usage when available, otherwise from the estimate, and records which.
- Capture the provider's terms URL and version into `licences` for every generated asset.
- Structured LLM output: pass the Pydantic model's JSON Schema to the provider's structured-output feature and validate the response with the same model. A validation failure is a retryable gate failure, not a crash.
- Keys come from `config/secrets.py`. Never log request headers or full prompts at INFO; log `request_hash`, model, cost and latency.
- Tests are offline, against cassettes or fakes. A live smoke test per adapter is marked `live` and costs under $0.50.
