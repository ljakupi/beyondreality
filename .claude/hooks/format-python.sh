#!/usr/bin/env bash
# PostToolUse hook for Edit and Write: format and lint-fix the Python file that
# was just changed. Lint problems that ruff can't fix are reported back to
# Claude (exit 2 on PostToolUse doesn't undo the edit; it shows stderr to Claude).
set -uo pipefail

input="$(cat)"
path="$(jq -r '.tool_input.file_path // ""' <<<"$input")"
project="${CLAUDE_PROJECT_DIR:-$PWD}"

[[ "$path" == *.py || "$path" == *.pyi ]] || exit 0
[[ -f "$path" ]] || exit 0
[[ -f "$project/pyproject.toml" ]] || exit 0   # nothing to run before M0 creates the project
command -v uv >/dev/null 2>&1 || exit 0

cd "$project" || exit 0

uv run --quiet ruff format --quiet "$path" >/dev/null 2>&1 || true

if ! out="$(uv run --quiet ruff check --fix --quiet "$path" 2>&1)"; then
  {
    echo "ruff found problems it could not fix in $path:"
    echo "$out" | head -40
  } >&2
  exit 2
fi

exit 0
