#!/usr/bin/env bash
# Regression tests for the guard hooks. Run: bash .claude/hooks/tests/test_hooks.sh
# Each case feeds a hook the JSON Claude Code would send and checks the outcome:
#   allow = exit 0 with no decision, ask = exit 0 with permissionDecision "ask", block = exit 2.
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pass=0 fail=0

# Throwaway repos so branch-dependent rules can be tested.
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
git -C "$tmp" init -q -b main main_repo
git -C "$tmp/main_repo" -c user.email=t@t -c user.name=t commit -q --allow-empty -m init
git -C "$tmp" init -q -b main feature_repo
git -C "$tmp/feature_repo" -c user.email=t@t -c user.name=t commit -q --allow-empty -m init
git -C "$tmp/feature_repo" switch -q -c feat/12-provider-cache
git -C "$tmp" init -q -b main empty_repo

outcome() {  # hook json
  local out code
  out="$(bash "$here/$1" <<<"$2" 2>/dev/null)"; code=$?
  if [[ $code -eq 2 ]]; then echo block
  elif [[ $code -eq 0 && "$out" == *'"ask"'* ]]; then echo ask
  elif [[ $code -eq 0 ]]; then echo allow
  else echo "error($code)"; fi
}

check() {  # expected hook json label
  local got; got="$(outcome "$2" "$3")"
  if [[ "$got" == "$1" ]]; then pass=$((pass + 1))
  else fail=$((fail + 1)); printf 'FAIL  %-6s got %-6s %s\n' "$1" "$got" "$4"; fi
}

bash_case() {  # expected cwd command
  check "$1" guard-bash.sh "$(jq -n --arg c "$3" --arg d "$2" '{tool_name:"Bash", cwd:$d, tool_input:{command:$c}}')" "$3  [$(basename "$2")]"
}

file_case() {  # expected tool path
  check "$1" guard-files.sh "$(jq -n --arg t "$2" --arg p "$3" '{tool_name:$t, tool_input:{file_path:$p}}')" "$2 $3"
}

F="$tmp/feature_repo" M="$tmp/main_repo" E="$tmp/empty_repo"

# --- guard-bash: allowed ---------------------------------------------------
bash_case allow "$F" "uv run pytest -m 'not live' -q"
bash_case allow "$F" "git push -u origin feat/12-provider-cache"
bash_case allow "$F" "git commit -m 'feat: add cache'"
bash_case allow "$E" "git commit -m 'chore: initial commit'"
bash_case allow "$F" "cat .env.example"
bash_case allow "$F" "rm -rf build/ .pytest_cache"
bash_case allow "$F" "uv run br run 'earth rings' --minutes 1.5 --dry-run"
bash_case allow "$F" "echo \$HOME"
bash_case allow "$F" "grep -r environment brstudio/"
bash_case allow "$F" "gh pr view 3"
bash_case allow "$F" "ls src/main.py"
# --- guard-bash: blocked ---------------------------------------------------
bash_case block "$F" "git push --force origin feat/12-provider-cache"
bash_case block "$F" "git push -f"
bash_case block "$F" "git push --force-with-lease"
bash_case block "$F" "git push origin +feat/12-x"
bash_case block "$F" "git push origin main"
bash_case block "$F" "git push origin HEAD:main"
bash_case block "$M" "git commit -m 'oops'"
bash_case block "$M" "git push"
bash_case block "$F" "git commit --no-verify -m x"
bash_case block "$F" "gh pr merge 4 --squash --admin"
bash_case block "$F" "gh pr merge 4 --squash --auto"
bash_case block "$F" "gh pr merge 4 --merge"
bash_case block "$F" "gh pr merge 4 --rebase"
bash_case block "$F" "gh pr merge 4"
bash_case block "$F" "gh api -X PUT repos/o/r/pulls/4/merge -f merge_method=squash"
bash_case block "$F" "gh pr merge 4 --squash && cat .env"
bash_case block "$F" "gh -R o/r pr merge 4 --merge"
bash_case block "$F" "gh --repo o/r pr merge 4 --squash --admin"
bash_case block "$F" "gh --repo=o/r pr merge 4 --rebase"
bash_case block "$F" "(gh pr merge 4 --merge)"
bash_case block "$F" "echo \$(gh pr merge 4 --admin -s)"
bash_case block "$F" "bash -c \"gh pr merge 4 --merge\""
bash_case block "$F" "/opt/homebrew/bin/gh pr merge 4 --rebase"
bash_case block "$F" "gh -Ro/r pr merge 4 --merge"
bash_case block "$F" "gh pr -R o/r merge 4 --merge"
bash_case block "$F" "gh pr --repo=o/r merge 4 --squash --admin"
bash_case block "$F" "gh pr merge 4 --admin --body 'see --help'"
bash_case block "$F" "gh pr merge 4 --merge --subject 'x -h'"
bash_case block "$F" "gh pr merge 4 --merge; gh pr view 4 --help"
bash_case block "$F" $'gh pr merge --help\ngh pr merge 4 --merge'
bash_case block "$F" $'gh pr merge --help\ngh pr merge 4 --squash --admin'
bash_case block "$F" "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'"
bash_case block "$F" "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {pullRequestId: \"x\"}) { clientMutationId } }'"
bash_case block "$F" "cat .env"
bash_case block "$F" "source .env && uv run br doctor"
bash_case block "$F" "grep KEY ./.env.local"
bash_case block "$F" "security find-generic-password -s brstudio -w"
bash_case block "$F" "printenv"
bash_case block "$F" "env | grep KEY"
bash_case block "$F" "rm -rf /"
bash_case block "$F" "rm -rf ~"
bash_case block "$F" "rm -fr .."
# --- guard-bash: ask -------------------------------------------------------
bash_case ask "$F" "uv run pytest -m live --budget-usd 2"
bash_case ask "$F" "uv run br run 'earth rings' --minutes 1.5"
bash_case ask "$F" "uv run br publish earth-rings"
bash_case ask "$F" "git reset --hard HEAD~1"
bash_case ask "$F" "git clean -fd"
bash_case ask "$F" "rm -rf library/earth-rings"
bash_case ask "$F" "gh pr merge 4 --squash --delete-branch --subject 'feat: add cache (#12)' --body-file /tmp/b.md"
bash_case ask "$F" "gh pr merge 4 -s -d"
bash_case ask "$F" "gh pr merge 4 -ds"
bash_case ask "$F" "gh -R o/r pr merge 4 --squash --match-head-commit abc123"
bash_case ask "$F" "gh pr merge 4 --squash && uv run br publish x"
bash_case ask "$F" "gh pr merge 4 --squash && gh pr view --help"
bash_case ask "$F" "gh pr --repo o/r merge 4 --squash"
bash_case ask "$F" $'gh pr merge --help\ngh pr merge 4 --squash'
bash_case allow "$F" "gh pr merge --help"
bash_case allow "$F" "  gh pr merge -h  "
bash_case allow "$F" "gh -R o/r pr list"
bash_case allow "$F" "gh pr view 4 --json mergeable,mergeStateStatus"
bash_case allow "$F" "git commit -F /tmp/msg.txt"

# --- guard-files -----------------------------------------------------------
P="/Users/me/beyondreality"
file_case allow Read  "$P/brstudio/providers/openai.py"
file_case allow Read  "$P/.claude/hooks/guard-bash.sh"
file_case ask   Edit  "$P/.claude/hooks/guard-bash.sh"
file_case ask   Write "$P/.claude/hooks/tests/test_hooks.sh"
file_case ask   Edit  "$P/.claude/scripts/pr-threads.sh"
file_case allow Edit  "$P/.claude/skills/implement-issue/SKILL.md"
file_case allow Read  "$P/.env.example"
file_case allow Edit  "$P/.env.example"
file_case allow Read  "$P/uv.lock"
file_case allow Read  "$P/schemas/edit_plan.v1.json"
file_case allow Write "$P/tests/fixtures/contracts/edit_plan.invalid.json"
file_case block Read  "$P/.env"
file_case block Edit  "$P/.env.local"
file_case block Read  "$P/certs/server.pem"
file_case block Read  "$P/client_secret_123.json"
file_case block Read  "$HOME/.ssh/id_ed25519"
file_case block Edit  "$P/uv.lock"
file_case block Write "$P/schemas/edit_plan.v1.json"
file_case block Write "$P/library/earth-rings/video/sh_0001.mp4"

# --- format-python + stop-checks: "checks pending" marker ----------------------
# A fake uv on PATH so these run where uv isn't installed (the CI hooks job).
mkdir -p "$tmp/bin"
printf '#!/usr/bin/env bash\nexit 0\n' >"$tmp/bin/uv"; chmod +x "$tmp/bin/uv"
S="$tmp/stop_repo"
git -C "$tmp" init -q -b main stop_repo
touch "$S/pyproject.toml"
git -C "$S" add pyproject.toml
git -C "$S" -c user.email=t@t -c user.name=t commit -q -m init
mk="$S/.git/brstudio-checks-pending"

expect() {  # label expected actual
  if [[ "$2" == "$3" ]]; then pass=$((pass + 1))
  else fail=$((fail + 1)); printf 'FAIL  %-6s got %-6s %s\n' "$2" "$3" "$1"; fi
}
run_hook() {  # hook json -> prints exit code
  PATH="$tmp/bin:$PATH" CLAUDE_PROJECT_DIR="$S" bash "$here/$1" <<<"$2" >/dev/null 2>&1; echo $?
}
stop_json='{"hook_event_name":"Stop","stop_hook_active":false}'

touch "$S/notes.md"
run_hook format-python.sh "$(jq -n --arg p "$S/notes.md" '{tool_name:"Write", tool_input:{file_path:$p}}')" >/dev/null
expect "format-python: no marker for a .md edit" absent "$([[ -f "$mk" ]] && echo present || echo absent)"
rm -f "$S/notes.md"

run_hook format-python.sh "$(jq -n --arg p "$HOME/.config/x.toml" '{tool_name:"Edit", tool_input:{file_path:$p}}')" >/dev/null
expect "format-python: no marker for a file outside the project" absent "$([[ -f "$mk" ]] && echo present || echo absent)"

run_hook format-python.sh "$(jq -n --arg p "$S/pyproject.toml" '{tool_name:"Edit", tool_input:{file_path:$p}}')" >/dev/null
expect "format-python: marker after a .toml edit" present "$([[ -f "$mk" ]] && echo present || echo absent)"
run_hook session-context.sh '{"hook_event_name":"SessionStart"}' >/dev/null
expect "session-context: clears the marker" absent "$([[ -f "$mk" ]] && echo present || echo absent)"

echo 'x = 1' >"$S/x.py"
run_hook format-python.sh "$(jq -n --arg p "$S/x.py" '{tool_name:"Edit", tool_input:{file_path:$p}}')" >/dev/null
expect "format-python: marker after a .py edit" present "$([[ -f "$mk" ]] && echo present || echo absent)"
git -C "$S" add x.py && git -C "$S" -c user.email=t@t -c user.name=t commit -q -m x   # committed in the same turn

printf 'check-fast:\n\t@false\n' >"$S/Makefile"; git -C "$S" add Makefile
git -C "$S" -c user.email=t@t -c user.name=t commit -q -m make
expect "stop-checks: failing gate blocks despite clean tree" 2 "$(run_hook stop-checks.sh "$stop_json")"
expect "stop-checks: marker kept after a failure" present "$([[ -f "$mk" ]] && echo present || echo absent)"
expect "stop-checks: stop_hook_active lets Claude stop" 0 \
  "$(run_hook stop-checks.sh '{"hook_event_name":"Stop","stop_hook_active":true}')"

printf 'check-fast:\n\t@true\n' >"$S/Makefile"; git -C "$S" add Makefile
git -C "$S" -c user.email=t@t -c user.name=t commit -q -m make
expect "stop-checks: passing gate allows stop" 0 "$(run_hook stop-checks.sh "$stop_json")"
expect "stop-checks: marker cleared after a pass" absent "$([[ -f "$mk" ]] && echo present || echo absent)"

printf 'check-fast:\n\t@false\n' >"$S/Makefile"; git -C "$S" add Makefile
git -C "$S" -c user.email=t@t -c user.name=t commit -q -m make
expect "stop-checks: nothing changed, no marker -> skip" 0 "$(run_hook stop-checks.sh "$stop_json")"

echo "hooks: $pass passed, $fail failed"
[[ $fail -eq 0 ]]
