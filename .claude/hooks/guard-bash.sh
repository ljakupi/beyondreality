#!/usr/bin/env bash
# PreToolUse guard for the Bash tool.
# Blocks (exit 2) commands that break the project's red lines, and asks for
# confirmation on risky-but-legitimate ones. Reads the hook JSON on stdin.
set -euo pipefail

input="$(cat)"
cmd="$(jq -r '.tool_input.command // ""' <<<"$input")"
cwd="$(jq -r '.cwd // empty' <<<"$input")"
[[ -n "$cwd" ]] || cwd="${CLAUDE_PROJECT_DIR:-$PWD}"

block() {
  echo "Blocked by .claude/hooks/guard-bash.sh: $1" >&2
  exit 2
}

# Asks are collected and sent together at the end, after every block rule has run,
# so one prompt names every risky part of a compound command.
reasons=()
ask() { reasons+=("$1"); }
finish() {
  if [[ ${#reasons[@]} -gt 0 ]]; then
    local joined
    joined="$(printf '%s\n' "${reasons[@]}")"
    jq -n --arg r "$joined" '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "ask", permissionDecisionReason: $r}}'
  fi
  exit 0
}

matches() { grep -Eq -- "$1" <<<"$cmd"; }

# --- History rewriting and bypassing checks --------------------------------
if matches '(^|[;&|[:space:]])git[[:space:]]+push\b.*([[:space:]]-f\b|--force\b|--force-with-lease\b|[[:space:]]\+[^[:space:]]+)'; then
  block "force-pushing is never allowed. Push a new commit instead."
fi
if matches '(^|[;&|[:space:]])git[[:space:]]+(commit|push|merge|rebase)\b.*--no-verify\b'; then
  block "--no-verify skips the project's checks. Fix the failing check instead."
fi

# --- Protected branches -----------------------------------------------------
if matches '(^|[;&|[:space:]])git[[:space:]]+push\b.*[[:space:]](origin[[:space:]]+)?(HEAD:)?(main|master)([[:space:]]|$)'; then
  block "pushing to main is not allowed. Push the feature branch and open a PR."
fi
if matches '(^|[;&|[:space:]])git[[:space:]]+(push|commit)\b'; then
  branch="$(git -C "$cwd" branch --show-current 2>/dev/null || true)"
  has_commits="$(git -C "$cwd" rev-parse --verify --quiet HEAD >/dev/null 2>&1 && echo yes || echo no)"
  if [[ "$branch" =~ ^(main|master)$ && "$has_commits" == "yes" ]]; then
    block "you are on '$branch'. Create a branch first: git switch -c <type>/<issue#>-<slug>."
  fi
fi
# Merging (ADR 0003): only `gh pr merge --squash`, only with the user's confirmation
# (asked at the end of this script), and never in a way that skips branch rules or that confirmation.
# `gh` may follow a subshell, quote or path (`(gh`, `"gh`, `/opt/homebrew/bin/gh`) and take -R/--repo
# before the subcommand. This is a guardrail, not a security boundary: indirection such as `$G pr merge`
# isn't caught here, and still meets the settings `ask` rule and the main ruleset.
# A repo flag (-R o/r, -Ro/r, --repo o/r, --repo=o/r) may sit after `gh` and between `pr` and `merge`.
repo_flags='([[:space:]]+(-R[^[:space:]]+|(-R|--repo)([[:space:]]+|=)[^[:space:]]+))*'
# shellcheck disable=SC1003  # the backslash is a literal member of the bracket expression
gh_lead='(^|[;&|[:space:](`"/\'"'"'])gh'"${repo_flags}"'[[:space:]]+'
pr_merge="${gh_lead}pr${repo_flags}[[:space:]]+merge\\b"
is_merge=no
# Only a command that is nothing but `gh pr merge --help` is exempt. Bash's =~ anchors ^ and $ to the
# whole string (grep would test each line, so a second line could hide a real merge).
help_only='^[[:space:]]*gh[[:space:]]+pr[[:space:]]+merge[[:space:]]+(--help|-h)[[:space:]]*$'
if matches "$pr_merge" && ! [[ $cmd =~ $help_only ]]; then
  is_merge=yes
fi
if [[ $is_merge == yes ]] && matches '[[:space:]](--admin|--auto)\b'; then
  block "--admin and --auto skip the checks or the user's confirmation. Wait for green CI and merge with --squash."
fi
if [[ $is_merge == yes ]] && ! matches '[[:space:]](--squash|-[A-Za-z]*s[A-Za-z]*)\b'; then
  block "PRs are squash-merged. Use: gh pr merge <pr> --squash --delete-branch."
fi
if matches "${gh_lead}api\\b.*(pulls/[0-9]+/merge\\b|mergePullRequest|enablePullRequestAutoMerge)"; then
  block "merge with 'gh pr merge <pr> --squash' so the user confirms it, not through the API."
fi

# --- Secrets ------------------------------------------------------------------
if matches '(^|[[:space:]/"'"'"'=<])\.env(\.[A-Za-z0-9_-]+)?([[:space:]"'"'"';|&>)]|$)' && ! matches '\.env\.example\b'; then
  block "commands that touch .env files are not allowed. Secrets live in the Keychain; use brstudio/config/secrets.py."
fi
if matches '(^|[;&|[:space:]])security[[:space:]]+(find-generic-password|find-internet-password|dump-keychain)\b'; then
  block "reading Keychain secrets from the shell is not allowed. Code reaches them through brstudio/config/secrets.py."
fi
if matches '(^|[;&|[:space:]])(printenv|env)([[:space:]]*($|[;&|]))'; then
  block "dumping the whole environment can leak keys. Print the one variable you need."
fi

# --- Destructive filesystem operations ---------------------------------------
# shellcheck disable=SC2016  # $HOME is matched literally
if matches '(^|[;&|[:space:]])rm[[:space:]]+(-[A-Za-z]*[rR][A-Za-z]*[[:space:]]+)+(/|~|\$HOME|\.\.?)(/?)([[:space:]]|$)'; then
  block "recursive delete of /, ~, . or .. is not allowed."
fi
if matches '(^|[;&|[:space:]])rm[[:space:]]+(-[A-Za-z]*[rR][A-Za-z]*[[:space:]]+)+([^;&|]*[[:space:]])?(\./)?(library|brand|prompts|\.git)(/[^[:space:];&|]*)?([[:space:]]|$)'; then
  ask "This recursively deletes a project data directory (library/, brand/, prompts/ or .git/). Confirm?"
fi

# --- Risky but sometimes legitimate -------------------------------------------
if matches '(^|[;&|[:space:]])git[[:space:]]+(reset[[:space:]]+--hard|clean[[:space:]]+-[A-Za-z]*f|checkout[[:space:]]+--[[:space:]]+\.|restore[[:space:]]+\.)'; then
  ask "This discards uncommitted work. Confirm?"
fi
if matches 'pytest\b.*-m[[:space:]]+["'"'"']?live' || { matches '(^|[[:space:]])br[[:space:]]+run\b' && ! matches '--dry-run'; }; then
  ask "This can make paid API calls (live tests or a real br run). Confirm the spend?"
fi
if matches '(^|[;&|[:space:]])(br[[:space:]]+publish|alembic[[:space:]]+downgrade)\b'; then
  ask "This publishes content or rolls back the database schema. Confirm?"
fi
if [[ $is_merge == yes ]]; then
  ask "Squash-merge this PR into main? This is your confirmation step for /implement-issue (ADR 0003)."
fi

finish
