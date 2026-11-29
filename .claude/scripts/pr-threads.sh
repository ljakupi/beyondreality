#!/usr/bin/env bash
# Print a PR's unresolved review threads as a JSON array ([] means none).
# Read-only. Used by /implement-issue before merging; allowed in .claude/settings.json so it doesn't prompt
# (a narrow allow on `gh api graphql` can't work, because the `gh api *` ask rule takes precedence).
# Usage: bash .claude/scripts/pr-threads.sh <pr-number>
set -euo pipefail

pr="${1:-}"
if [[ ! "$pr" =~ ^[0-9]+$ ]]; then
  echo "usage: $0 <pr-number>" >&2
  exit 2
fi

# shellcheck disable=SC2016  # $owner, $repo and $pr are GraphQL variables, not shell ones
query='query($owner:String!,$repo:String!,$pr:Int!){
  repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){
      reviewThreads(first:100){
        nodes{ isResolved isOutdated path line comments(first:20){ nodes{ author{login} body } } }
      }
    }
  }
}'

gh api graphql -F owner='{owner}' -F repo='{repo}' -F pr="$pr" -f query="$query" \
  --jq '[.data.repository.pullRequest.reviewThreads.nodes[] | select(.isResolved | not)
         | {path, line, outdated: .isOutdated,
            comments: [.comments.nodes[] | {author: .author.login, body}]}]'
