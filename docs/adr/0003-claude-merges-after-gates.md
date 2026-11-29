# 0003. Claude merges its PRs after the gates, with the user confirming

- Status: Accepted
- Date: 2026-11-29
- Issue / PR: setup change, no issue (amends [0002](0002-claude-code-working-setup.md))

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

- `guard-bash.sh` asks on every `gh pr merge`. It blocks a merge without `--squash`, with `--admin` or `--auto`,
  and through `gh api .../pulls/N/merge`.
- `gh pr merge` is in `ask` in `.claude/settings.json`, so the prompt appears even if the hook is removed.
- The `main` ruleset still requires a PR and both CI checks, and blocks force-pushes.

## Consequences

- Good: each issue runs from start to closed in one session, and the user's effort per PR drops to one click
  plus any human-only checks.
- Bad / accepted costs: the merge confirmation can turn into a reflex click. That makes the reviewer agent's
  verdict, and the user's spot checks of a milestone's acceptance issue, the real review.
- Revisit when: a bad merge reaches `main`, or the user wants a stricter gate (for example a required review from
  a second account, or auto-merge for `type:docs` only).
