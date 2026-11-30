# 0003. Claude merges its PRs after the gates, with the user confirming

- Status: Accepted
- Date: 2026-11-29
- Issue / PR: setup change, no issue (amends [0002](0002-claude-code-working-setup.md); the `gh api` ask rule is relaxed by [0006](0006-github-steps-without-prompts.md))

## Context

ADR 0002 had Claude open PRs and stop, and a human review and merge each one. With 79 issues in the backlog,
the user wants `/implement-issue` to carry each issue through to the end: PR review, merge, and closing the issue
and milestone. The `main` ruleset already requires a PR and green CI, and it can't require an approval, because
PRs are opened under the user's own account.

## Options considered

1. **Keep human merges (0002).** The most control, but every issue needs a separate manual step, and context is
   lost between the PR and the merge.
2. **Fully automatic merge** once CI and the reviewer agent pass. The fastest, but no human sees a change before
   it lands, and the only judge is a model.
3. **Claude merges, the user confirms each merge.** Claude does the PR review loop (CI, comments, a re-review of
   new commits) and asks the user to run human-only checks in a question dialog. The `gh pr merge` command itself
   always triggers a permission prompt.

## Decision

Option 3, with these choices the user confirmed:

- **Squash merges only.** One commit per issue on `main`, titled `<type>: <summary> (#N)`.
- **Human-only acceptance criteria** (paid live runs, manual imports, submissions) block the merge until the user
  confirms they passed.
- **After the merge:** delete the branch, comment on the issue with the evidence, and close the milestone when its
  last issue closes.

How it's enforced:

- `guard-bash.sh` asks on every `gh pr merge`, including `gh -R <repo> pr merge`, `(gh …)`, `bash -c "gh …"` and
  full paths to `gh`. It blocks a merge without `--squash`, with `--admin` or `--auto`, and through the API
  (REST `pulls/N/merge`, GraphQL `mergePullRequest` and `enablePullRequestAutoMerge`).
- `gh pr merge` is in `ask` in `.claude/settings.json`, so the prompt appears even if the hook is removed.
- The skill merges with `--match-head-commit <reviewed-sha>`, so a commit pushed after the review makes the merge fail.
- The `main` ruleset still requires a PR and both CI checks, and blocks force-pushes. It now allows only squash
  merges, and the repo settings have merge commits and rebase merges turned off, so squash-only holds on the
  server too (for the user's manual merges as well).
- Unresolved inline review threads are read with `.claude/scripts/pr-threads.sh`, a read-only script that
  settings allow. A narrow allow on `gh api graphql` couldn't work, because the `gh api *` ask rule wins.
- `guard-files.sh` asks the user before any Edit or Write to `.claude/hooks/**` or `.claude/scripts/**`, so the
  guards and the allowed script can't change without the user's approval. (Shell edits through Bash aren't caught;
  PR review covers those.)

The hook is a guardrail, not a security boundary. Indirection (a variable holding `gh`, an alias, a script run by
an allowed command) can get past pattern matching. What stays in place regardless is the settings `ask` rule,
the server-side ruleset, and the user's confirmation click.

## Consequences

- Good: each issue runs from start to closed in one session, and the user's effort per PR drops to one click
  plus any human-only checks.
- Bad / accepted costs: the merge confirmation can turn into a reflex click. That makes the reviewer agent's
  verdict, and the user's spot checks of a milestone's acceptance issue, the real review.
- Revisit when: a bad merge reaches `main`, or the user wants a stricter gate (for example a required review from
  a second account, or auto-merge for `type:docs` only).
