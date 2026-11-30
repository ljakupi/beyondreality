# 0006. GitHub steps run without prompts; only the merge asks

- Status: Accepted
- Date: 2026-11-30
- Issue / PR: setup change, no issue (amends [0002](0002-claude-code-working-setup.md) and [0003](0003-claude-merges-after-gates.md))

## Context

ADR 0002 put `git push`, `gh pr create`, `gh issue create/edit/close`, `gh label create` and `gh api` in the `ask`
list of `.claude/settings.json`. Since ADR 0003, `/implement-issue` carries every issue to the end, so one issue
means a prompt for each push, the PR, the issue close, the milestone close and every `gh api` read. The user asked
to stop approving these one by one (2026-11-30). The prompts were turning into reflex clicks, which is the risk
ADR 0003 already names for the merge confirmation.

The dangerous cases don't depend on these prompts. `guard-bash.sh` blocks force-pushes, pushes to `main`, commits
on `main`, and every merge path except a confirmed `gh pr merge --squash`. The settings `deny` list blocks
force-pushes and `gh repo delete`, and the `main` ruleset on GitHub requires a PR with green CI.

## Options considered

1. **Keep the prompts (0002).**
   - Pros: the user sees every outward action.
   - Cons: several clicks per issue, so they turn into reflex approvals.
2. **Allow only the `/implement-issue` loop** (push, PR, issue close, milestone close).
   - Pros: narrower.
   - Cons: `/plan-issues` still prompts for each issue and label it creates, and `gh api` reads still prompt.
3. **Allow every GitHub step except the merge, including all of `gh api`.**
   - Pros: no prompts for routine GitHub work.
   - Cons: an allowed `gh api` call can change repository settings.

## Decision

Option 3 (the user chose it on 2026-11-30):

- `git push`, `gh pr create`, `gh issue create/edit/close`, `gh label create` and `gh api` move from `ask` to `allow`.
- `gh pr merge` stays in `ask`, and `guard-bash.sh` still asks for it, so the squash-merge is still the user's
  confirmation step (ADR 0003, red line 9).
- `gh api` calls containing `DELETE`/`delete` stay in `ask`. No workflow step deletes anything through the API,
  so a prompt there is a cheap safety net. Ask rules win over allow rules.
- Installs (`uv add`, `brew`), schema rollbacks, publishing, `dropdb` and `psql` still ask.

## Consequences

- Good: an issue runs from branch to merge with one prompt, the merge, plus any human-only checks.
- Bad / accepted costs:
  - Claude can push branches, open PRs, file and close issues, and change the repository through `gh api`
    without asking each time. The hook, the `deny` list and the server-side ruleset are what stop the harmful
    cases.
  - The hook is a guardrail, not a security boundary (ADR 0003). Unlike before, a bypass of it no longer meets
    an `ask` rule for `git push`.
- Revisit when: an unwanted push, issue or repository change happens without a prompt, or the repository gains
  collaborators or secrets that make outward actions riskier.
