#!/usr/bin/env bash
# SessionStart hook: tell Claude which branch and issue it is on, and what is
# uncommitted, so a resumed session picks up the right task.
set -uo pipefail

cat >/dev/null  # drain stdin
project="${CLAUDE_PROJECT_DIR:-$PWD}"
cd "$project" 2>/dev/null || exit 0
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0

branch="$(git branch --show-current 2>/dev/null)"
ctx="Git branch: ${branch:-detached}."

if [[ "$branch" =~ ^[a-z]+/([0-9]+)- ]]; then
  issue="${BASH_REMATCH[1]}"
  ctx+=" This branch implements GitHub issue #$issue (read it with: gh issue view $issue --comments)."
fi

dirty="$(git status --porcelain 2>/dev/null | head -15)"
if [[ -n "$dirty" ]]; then
  ctx+=$'\nUncommitted changes:\n'"$dirty"
fi

jq -n --arg c "$ctx" '{hookSpecificOutput: {hookEventName: "SessionStart", additionalContext: $c}}'
exit 0
