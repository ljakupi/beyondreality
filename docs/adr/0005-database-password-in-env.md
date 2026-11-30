# 0005. The database password may live in `BR_DATABASE_URL`

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: #3 (where it was raised), #5

## Context

Red line 2 in `CLAUDE.md` says secrets live only in the macOS Keychain and `.env` holds non-secrets. The database
connection is one setting, `BR_DATABASE_URL` (#3). A PostgreSQL URL can carry a password
(`postgresql+psycopg://user:pass@host/db`).

The default setup has no password: Homebrew Postgres on localhost with trust authentication, and the URL defaults to
`postgresql+psycopg://localhost:5432/brstudio`. CI uses a throwaway container whose password is public in the
workflow file. The reviewer of #3 asked whether a password-protected database must keep its password in the Keychain.

## Options considered

1. **Keychain only.**
   - Pros: no exceptions to red line 2.
   - Cons: the URL has to be split into a passwordless part in `.env` and a password in the Keychain, then joined in
     code. That means more moving parts for a credential that in practice protects a local or throwaway database.
2. **Allow the password in the URL, in `.env` or the environment.**
   - Pros: one setting, standard libpq form, works the same locally and in CI.
   - Cons: a credential sits in a plain-text file, which is git-ignored.

## Decision

We allow a database password inside `BR_DATABASE_URL` (the user decided this on 2026-11-30). It's the **only**
exception to red line 2. API keys and platform tokens still live only in the Keychain, and `br secrets` (#4) doesn't
manage the database password.

## Consequences

- Good: one setting, and no Keychain lookup in the database layer.
- Bad / accepted costs: `.env` may now hold a credential. Mitigations:
  - `.env` is git-ignored.
  - `br config show` masks the password, in the userinfo and in a `password=` query parameter.
  - Code must never log the URL unmasked; use `mask_url_password()`.
  - Test failure messages mask it too.
- Revisit when: the database moves off the laptop to a shared or hosted server, or holds data that needs real
  protection. Then move the password to the Keychain.
