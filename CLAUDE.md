# Beyond Reality Studio (`brstudio`)

A local Python app (CLI `br`) that takes a documentary from an idea to a published YouTube video.
It orchestrates AI providers (OpenAI, Anthropic, ElevenLabs, Higgsfield), keeps state in PostgreSQL,
writes a vendor-neutral `edit_plan.json`, and hands assembly to an editor adapter (FFmpeg first,
Premiere later). The one required human step is the final review (L0 gate).

- Full plan, milestones and acceptance criteria: `IMPLEMENTATION_PLAN.md`
- Architecture and invariants: `docs/ARCHITECTURE.md`. Decisions: `docs/adr/` (read the index before you change a design).
- Work arrives as GitHub issues on `ljakupi/beyondreality`, one milestone task at a time.

## Commands

Toolchain: Python 3.12 managed by `uv`. Always use `uv run …`, never bare `python`/`pip`.

| Task | Command |
| --- | --- |
| Install deps | `uv sync` |
| All checks (must be green before a PR) | `make check` (ruff check, ruff format --check, lint-imports, mypy, pytest -m "not live") |
| Fast gate (run by the Stop hook) | `make check-fast` (ruff check, ruff format --check, lint-imports, mypy, unit tests; stops at the first failure) |
| Import rules | `uv run lint-imports` (the dependency rules, declared in `pyproject.toml` under `[tool.importlinter]`) |
| Re-export JSON Schemas (after changing a contract) | `make schemas` (writes `schemas/<kind>.v<major>.json`; a test fails if you forget) |
| Validate an artifact file | `uv run br validate <kind> <file>` (exit 0 valid, 1 invalid with the problems listed) |
| Check the brand bible | `uv run br brand check` (validates `brand/brand_bible.yaml` and the files it refers to; placeholder voices are warnings) |
| Hook tests (after editing `.claude/hooks/`) | `bash .claude/hooks/tests/test_hooks.sh` |
| One test | `uv run pytest tests/path/test_x.py::test_name -q` |
| Lint / format | `uv run ruff check --fix .` / `uv run ruff format .` |
| Types | `uv run mypy brstudio tests` |
| Live tests (cost money, only when asked) | `make smoke-live` (every live test, capped at $2 in all; needs Postgres, records spend under a `smoke-live-*` production and cassettes under `tests/cassettes/<vendor>/live/`). One file: `uv run pytest -m live --budget-usd 2 <file>`. A plain `pytest` deselects them; `-m live` without a budget refuses. |
| Migrations | `uv run alembic revision --autogenerate -m "<msg>"`, then `uv run alembic upgrade head` |
| Effective settings | `uv run br config show` (every setting is documented in `.env.example`) |
| Offline (fake providers, $0) | `uv run br --offline <command>` or `BR_OFFLINE=1` |
| See what the fakes make | `uv run br demo` (writes `library/_demos/NNNN-offline-demo/`) |
| Environment check | `uv run br doctor` (`--json` for scripts). Exits 1 only on a failure; a missing key is a warning. Ends with a free auth check per vendor (skipped offline). |
| Start a production | `uv run br new "<topic>" --minutes N [--pillar science] [--slug x]` (rows + `library/NNNN-<slug>/`) |
| Run the pipeline | `uv run br run "<topic>" --minutes N [--offline]` (finds or starts the production, runs each stage, prints the cost; a rerun reuses saved stages, ADR 0019). A live run prints the estimate and asks first (`--yes` skips the question, ADR 0025). |
| Pick a look, review stills first | `uv run br run "<topic>" --minutes N --look <name> --stop-after keyframes` (looks are in the brand bible; the production keeps its look; rerun without `--stop-after` to make the clips from the saved stills at $0 for them, ADR 0032) |
| Redo a still before the clips | `uv run br retake <slug> <shot>… [--seed N] [--prompt-file f \| --note "…"…] [--reference img]…` (a new take, the shot's storyboard prompt replaced, or `--note` instructions appended to it (one shot, within the prompt word limit); `--reference` adds an image after the look's own, named `@image_2`… in the prompt; saves new keyframes (and storyboard) versions the next `br run` reuses; refused once narration or clips exist; priced and confirmed first). `br retake <slug> --subject "<note subject>" [--seed N] [--note "…"]…` redoes a recurring subject's reference still (`--note` added to its prompt) and the still of every shot that shows it, in one new keyframes version |
| Estimate a run | `uv run br run "<topic>" --minutes N --dry-run` (planned calls per provider and model, priced like the real adapters; fakes, no keys, nothing kept; exits 1 listing what a live run would stop at) |
| Production status | `uv run br status <slug>` (folder, saved artifact versions, asset count) |
| Spending per production | `uv run br cost <slug>` (reads the `provider_calls` ledger) |
| Set a production's budget | `--budget USD` on `br new` or `br run` (default $20; changes an existing production's, never below what it has spent) |
| One-off still or clip (paid) | `uv run br try still --prompt "…" [--model k] [--reference img]…` / `uv run br try clip --keyframe img --prompt "…" [--model k] [--end-frame img] [--seconds N]` (priced and confirmed first; recorded under `--slug try`; saved as `images/try-*` or `video/try-*` in its folder; `--offline` uses fakes) |
| API keys | `uv run br secrets status` (present/missing only). The user stores keys with `uv run br secrets set <name>`; Claude never does. |

## Red lines (hooks and permission rules enforce most of these)

1. **No paid API calls in tests.** Unit tests use the fake providers (`brstudio/providers/fakes/`) and fixtures. Adapter tests replay
   `vcrpy` cassettes. Anything live is marked `@pytest.mark.live` and runs only on request.
2. **Secrets live only in the macOS Keychain**, reached through `brstudio/config/secrets.py` (`keyring`).
   `.env` holds non-secrets. The one exception: a database password may sit in `BR_DATABASE_URL` (ADR 0005).
   Never log that URL unmasked. Never read, print, log or commit a key. Never put one in a fixture or cassette
   (cassettes must filter `Authorization`, `xi-api-key`, `x-api-key` headers).
3. **Every provider call goes through `brstudio/providers/`**: cache, cost ledger, budget check, retries.
   No stage, editor or gate imports a vendor SDK directly.
4. **Never publish without an `approvals` row** with `decision = approved`. Uploads start `private`.
   AI disclosure is always set.
5. **Budget is enforced in code**: no paid call starts if it would exceed `productions.budget_usd`.
   Spending pauses at 90%.
6. **The model that grades an output never produced it.** Critic and fact-check calls go to Anthropic;
   generation goes to OpenAI/Higgsfield/ElevenLabs. The critic never sees the generator's reasoning.
7. **`edit_plan.json` is built by deterministic code**, never written by an LLM.
8. **Model IDs and prices live in `brstudio/config/models.yaml`**, gate thresholds in `brstudio/config/gates.yaml`. Never hard-code them.
9. Never `git push --force`, never push to `main`. Merge only as the last phase of `/implement-issue`: squash, after
   green CI, a reviewer APPROVE and the user's human-only checks, with the user confirming the merge (ADR 0003).

## Architecture invariants

- **Contracts first.** Every stage reads and writes typed, versioned Pydantic v2 artifacts (`brstudio/contracts/`).
  Changing a contract means bumping `schema_version`, re-exporting JSON Schema to `schemas/`, and updating fixtures.
- **Stages** live in `brstudio/stages/<name>.py`. Each exposes `run()` and `gate()`, is idempotent, and is resumable from
  `stage_runs`. A failed gate retries with the gate's feedback, then falls back, then escalates. Use `/new-stage`.
- **Providers** implement async submit/poll with `httpx`, are keyed by `request_hash` for the cache, and record
  every call in `provider_calls`. Use `/new-provider`.
- **Editors** implement `EditorAdapter` (`capabilities`, `build`, `render`) and never reach into stage internals.
- **Dependency direction:** `cli` → `orchestrator` → `stages` → (`providers`, `media`, `editors`, `contracts`).
  Stages never import `db` or `store`: the orchestrator persists what they make.
  `contracts` imports nothing from the app. `providers` never import `stages`. No cycles. `lint-imports` enforces these.
- Database rows that point at files store the path **and** a SHA-256. Media goes under `library/` (git-ignored).
- Every schema change ships with an Alembic migration in the same PR, with a working `downgrade()`.

## Code conventions

- Fully typed, `mypy --strict` clean. No `Any` in public signatures without a comment saying why.
- Small modules with one responsibility. Pure functions for logic, side effects at the edges (I/O, HTTP, DB, FFmpeg).
- Inject dependencies (clients, clock, filesystem roots) through constructors or parameters. No module-level singletons
  except settings.
- Raise typed errors from `brstudio/errors.py`. Never swallow exceptions; never use bare `except:`.
- Structured logging (`structlog`) with `production_id`, `stage`, `attempt`. No `print` outside the CLI layer.
- Use `pathlib.Path`, timezone-aware UTC `datetime`, `Decimal` for money.
- Tests: `pytest`, arrange/act/assert, one behaviour per test, named `test_<unit>_<behaviour>`. Write the failing
  test first for bug fixes.

## Workflow

1. One GitHub issue = one branch = one PR. Branch name: `<type>/<issue#>-<slug>`, e.g. `feat/12-provider-cache`.
   Start with `/implement-issue <number>`.
2. Plan before code for anything over ~50 lines. State the files, tests and any ADR the change needs.
3. Commits use Conventional Commits (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`), with
   `Refs #<issue>` in the body. The PR body says `Closes #<issue>`.
4. Before opening a PR: `make check` green, then have the `reviewer` subagent review the diff against the issue's
   acceptance criteria. Fix what it finds or say why not.
5. After the PR: wait for green CI, resolve PR comments, ask the user to run any human-only checks, then
   squash-merge (the user confirms), close the issue with a summary comment, and close the milestone if it's done.
6. Record a decision that would surprise a future reader as an ADR (`/write-adr`).

## Claude Code setup

Skills: `/implement-issue`, `/plan-issues`, `/new-stage`, `/new-provider`, `/db-migration`, `/write-adr`.
Agents: `reviewer` (read-only, run before every PR), `provider-integrator`, `prompt-smith`.
Area conventions load from `.claude/rules/` when you touch matching files. The rationale is in `docs/adr/0002`.
If a hook blocks a command, don't work around it. Its message says what to do instead.

## Gotchas

- FFmpeg/FFprobe come from the user's PATH (currently a miniconda build). `br doctor` reports their versions and the H.264 encoders.
- Postgres is Homebrew `postgresql@17` (setup in `docs/setup.md`); CI runs `postgres:17`, and both use psycopg 3.
  Its binaries are keg-only, so `psql` lives at `/opt/homebrew/opt/postgresql@17/bin/psql`.
  DB tests (marked `integration`) create a throwaway `brstudio_test_*` database on the configured server and roll
  back each test; they never touch the dev database. If Postgres is down they're skipped locally but fail in CI.
- Migrations live in `brstudio/db/migrations/versions/`. `uv run alembic …` reads the URL from settings, not `alembic.ini`.
- YouTube and TikTok API uploads stay private until their audits pass. That's expected, not a bug.
