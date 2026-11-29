---
paths:
  - "brstudio/publish/**"
  - "brstudio/review/**"
  - "brstudio/analytics/**"
---
# Review, publish and analytics

- Publishing code checks for an `approvals` row with `decision = approved` for this exact production and render hash, and refuses otherwise. That check has its own test.
- Uploads start `private`. Going public is a separate, scheduled step. The AI-use disclosure flag is always set; no code path turns it off.
- Upload metadata (title, description with citations, tags, chapters) comes from the packaging artifact, not from new LLM calls at publish time.
- Platform OAuth tokens live in the Keychain, with the minimum scopes needed.
- Review app (FastAPI + HTMX): binds to `127.0.0.1` only, uses server-rendered templates, has CSRF protection on every form, and escapes all user and model text. No JavaScript build step.
- Reject notes are stored per shot, line or title and become targeted reruns, never a full regeneration.
- Analytics pulls are idempotent per `(publication_id, date)` (upsert).
