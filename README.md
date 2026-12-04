# Beyond Reality Studio (`brstudio`)

A local Python app, run as the `br` CLI, that takes a documentary from an idea to a published YouTube video.
It orchestrates AI providers, keeps state in PostgreSQL and hands assembly to an editor adapter.
The final review is always a human step.

- Plan and milestones: [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)
- Architecture and invariants: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), decisions in [docs/adr/](docs/adr/README.md)
- Contributor and Claude Code conventions: [CLAUDE.md](CLAUDE.md)

## Quick start

You need macOS (or Linux) with [uv](https://docs.astral.sh/uv/) installed. uv fetches Python 3.12 if it's missing.

```bash
git clone https://github.com/ljakupi/beyondreality.git
cd beyondreality
uv sync                 # create .venv and install brstudio with its dev tools
uv run br --help        # the CLI
uv run br --version
uv run br doctor        # can this machine run the pipeline? (FFmpeg, Postgres, keys, disk)
make check              # lint, format check, import rules, mypy --strict, offline tests
```

The database tests need a local PostgreSQL 17 (they're skipped without one). Install it and create the dev database
with [docs/setup.md](docs/setup.md).

## Configuration

Settings come from `BR_*` environment variables, then a `.env` file in the working directory, then defaults.
Copy `.env.example` to `.env` and uncomment what you change; it lists every setting.
`uv run br config show` prints the effective values. A misspelt `BR_*` name is an error, not silently ignored.
API keys never go in `.env`: they live in the macOS Keychain, under the service `brstudio`.

```bash
uv run br secrets set openai     # prompts for the key without echoing it; also anthropic, elevenlabs, higgsfield
                                 # (higgsfield takes both parts as one value: <key id>:<key secret>)
uv run br secrets status         # each key as present or missing, never its value
```

Run the pipeline on a topic. It starts the production (or picks it up again), runs each stage, and ends
with a cost report. Today that's the script, then the storyboard. A second run reuses what's saved
and calls nothing.

```bash
uv run br run "What if Earth had rings" --minutes 1.5 --offline   # fake providers, $0
uv run br run "What if Earth had rings" --minutes 1.5 --dry-run   # planned calls and estimated cost, $0
uv run br run "What if Earth had rings" --minutes 1.5             # real providers: shows the estimate, asks, then spends
```

Every paid provider call is recorded in the cost ledger and checked against the production's budget first
(spending pauses at 90%). See what a production has spent:

```bash
uv run br cost earth-rings       # total against the budget, then a line per provider and model
```

Logs go to stderr. They're readable on a terminal and JSON otherwise.
Use `br -v …` for debug logs and `br --log-json …` to force JSON.

## Development

| Task | Command |
| --- | --- |
| All checks (must be green before a PR) | `make check` |
| Fast gate (lint, import rules, types, quick offline tests) | `make check-fast` |
| Tests only | `make test` |
| Lint / format | `make lint` / `make format` |
| Re-export JSON Schemas after a contract change | `make schemas` |
| Check an artifact file against its contract | `uv run br validate gate_result path/to/file.json` |
| Check the brand bible (voice, look, pacing, banned claims) | `uv run br brand check` |
| Live tests (paid APIs, only on purpose) | `uv run pytest -m live --budget-usd 2` |

A plain `uv run pytest` never runs live tests. Selecting them with `-m live` without `--budget-usd` refuses to start.
