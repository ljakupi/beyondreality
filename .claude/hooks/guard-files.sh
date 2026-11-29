#!/usr/bin/env bash
# PreToolUse guard for Read, Edit and Write.
# Keeps secrets and generated or vendored files out of Claude's reach.
set -euo pipefail

input="$(cat)"
tool="$(jq -r '.tool_name // ""' <<<"$input")"
path="$(jq -r '.tool_input.file_path // .tool_input.notebook_path // ""' <<<"$input")"
[[ -n "$path" ]] || exit 0

base="$(basename "$path")"

block() {
  echo "Blocked by .claude/hooks/guard-files.sh: $1" >&2
  exit 2
}

# Secrets: .env* (except the template), key material, credential files.
if [[ "$base" =~ ^\.env(\..+)?$ && "$base" != ".env.example" ]]; then
  block "$base may hold secrets. Secrets live in the Keychain; .env.example documents the non-secret settings."
fi
if [[ "$base" =~ \.(pem|key|p12|pfx|keychain|keychain-db)$ || "$base" =~ ^(id_rsa|id_ed25519|credentials\.json|client_secret.*\.json|token\.json)$ ]]; then
  block "$base looks like key or credential material."
fi
if [[ "$path" == "$HOME/.ssh/"* || "$path" == "$HOME/.aws/"* || "$path" == "$HOME/Library/Keychains/"* ]]; then
  block "personal credential directories are off limits."
fi

# Generated or managed files: edit their source instead.
if [[ "$tool" != "Read" ]]; then
  case "$path" in
    */uv.lock)
      block "uv.lock is generated. Change pyproject.toml and run 'uv lock' or 'uv add'." ;;
    */schemas/*.json)
      block "schemas/*.json are exported from the Pydantic models in brstudio/contracts/. Edit the model and re-export." ;;
    */library/*)
      block "library/ holds generated media and caches. Produce files through the pipeline, not by hand." ;;
    */.git/*)
      block "don't edit git internals." ;;
    */.claude/hooks/*|*/.claude/scripts/*)
      # The guards and the allowed scripts are the merge gate's own machinery (ADR 0003), so the user
      # approves every change to them. Shell edits through Bash aren't caught here; PR review covers those.
      jq -n --arg r "$base is part of the guard hooks or an allowed script. Approve this change to it?" \
        '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "ask", permissionDecisionReason: $r}}'
      exit 0 ;;
  esac
fi

exit 0
