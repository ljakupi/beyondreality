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
make check              # lint, format check, mypy --strict, offline tests
```

## Development

| Task | Command |
| --- | --- |
| All checks (must be green before a PR) | `make check` |
| Fast gate (lint, types, quick offline tests) | `make check-fast` |
| Tests only | `make test` |
| Lint / format | `make lint` / `make format` |
| Live tests (paid APIs, only on purpose) | `uv run pytest -m live --budget-usd 2` |

A plain `uv run pytest` never runs live tests. Selecting them with `-m live` without `--budget-usd` refuses to start.
