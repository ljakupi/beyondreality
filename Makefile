.DEFAULT_GOAL := help
.PHONY: help check check-fast test smoke-live lint format schemas

UV := uv run --quiet

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

check: ## Everything CI runs: lint, format check, import rules, mypy --strict, offline tests
	$(UV) ruff check .
	$(UV) ruff format --check .
	$(UV) lint-imports --no-logo
	$(UV) mypy brstudio tests
	$(UV) pytest -m "not live"

check-fast: ## Quick gate for the Stop hook: lint, import rules, types, unit tests, stop at first failure
	$(UV) ruff check .
	$(UV) ruff format --check .
	$(UV) lint-imports --no-logo
	$(UV) mypy brstudio tests
	$(UV) pytest -m "not live and not integration" -x -q --no-header

test: ## Offline tests (no paid APIs)
	$(UV) pytest -m "not live"

smoke-live: ## Every live smoke test, capped at 2 USD in all (COSTS MONEY; needs keys and Postgres)
	$(UV) pytest -m live --budget-usd 2

lint: ## Lint and fix what ruff can
	$(UV) ruff check --fix .

format: ## Format the code
	$(UV) ruff format .

schemas: ## Re-export schemas/*.json from the contract models (never hand-edit them)
	$(UV) br export-schemas schemas
