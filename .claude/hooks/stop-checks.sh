#!/usr/bin/env bash
# Stop hook: before Claude ends a turn in which Python files changed, run the
# fast quality gate (lint, types, offline tests). On failure, exit 2 keeps
# Claude working and feeds it the failure output.
set -uo pipefail

input="$(cat)"
project="${CLAUDE_PROJECT_DIR:-$PWD}"

# Don't loop: if Claude is already continuing because of this hook, let it stop.
[[ "$(jq -r '.stop_hook_active // false' <<<"$input")" == "true" ]] && exit 0

[[ -f "$project/pyproject.toml" ]] || exit 0
command -v uv >/dev/null 2>&1 || exit 0
cd "$project" || exit 0
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0

# Only run when Python, config or migration files differ from HEAD (or are untracked).
changed="$(
  { git diff --name-only HEAD -- 2>/dev/null || git diff --name-only --cached -- 2>/dev/null
    git ls-files --others --exclude-standard
  } | grep -E '\.(py|pyi|toml|ya?ml|ini|cfg)$' | sort -u
)"
[[ -n "$changed" ]] || exit 0

log="$(mktemp -t brstudio-stop-check)"
trap 'rm -f "$log"' EXIT

if grep -q '^check-fast:' Makefile 2>/dev/null; then
  make --no-print-directory check-fast >"$log" 2>&1
else
  {
    uv run --quiet ruff check . &&
    uv run --quiet ruff format --check . &&
    uv run --quiet mypy brstudio &&
    uv run --quiet pytest -m "not live" -x -q --no-header -p no:cacheprovider
  } >"$log" 2>&1
fi
status=$?

if [[ $status -ne 0 ]]; then
  {
    echo "Quality gate failed (lint, types or offline tests). Fix it before finishing, or say clearly why you are leaving it."
    echo "--- last 60 lines ---"
    tail -60 "$log"
  } >&2
  exit 2
fi

exit 0
