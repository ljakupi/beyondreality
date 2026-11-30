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

Most dangerous cases don't depend on these prompts:
- `guard-bash.sh` blocks force-pushes, literal pushes to `main` and commits on `main`. It asks on every
  `gh pr merge` and blocks the known API merge patterns. It's a guardrail, not a security boundary (ADR 0003).
- The settings `deny` list blocks force-pushes and `gh repo delete`.
- The `main` ruleset on GitHub requires a PR with green CI.

A review of the first draft found three paths that only the old `ask` rules had covered:
- a merge through `gh api` that the hook's patterns miss, such as `pulls/$PR/merge`
- `gh api` turning off the `main` ruleset or branch protection
- refspec pushes to `main`, such as `git push origin feat/x:main` or `git push origin :main`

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
- Narrow `ask` rules cover what no workflow step does. Ask rules win over allow rules, so these still prompt
  inside the broad allows:
  - `gh api` calls containing `DELETE`/`delete`
  - `gh api` calls containing `merge`/`Merge`: the REST `pulls/N/merge` and `merges` endpoints and the GraphQL
    merge mutations
  - `gh api` calls containing `rulesets` or `protection`
  - `git push` with `:main`, `:master`, `refs/heads/main` or `refs/heads/master`
- Installs (`uv add`, `brew`), schema rollbacks, publishing, `dropdb` and `psql` still ask.
- Known gaps, accepted like ADR 0003's indirection: a GraphQL mutation read from a file (`gh api graphql -F
  query=@q.graphql`), and a refspec held in a variable. ADR 0003's line that a narrow `gh api graphql` allow
  "couldn't work" no longer applies, but `.claude/scripts/pr-threads.sh` stays: it's read-only and checks its input.

## Consequences

- Good: an issue runs from branch to merge with one prompt, the merge, plus any human-only checks.
- Bad / accepted costs:
  - Claude can push branches, open PRs, file and close issues, and change the repository through `gh api`
    without asking each time. The hook, the `deny` list and the server-side ruleset are what stop the harmful
    cases.
  - The hook is a guardrail, not a security boundary (ADR 0003). A bypass of both the hook and the narrow `ask`
    rules (the known gaps above) no longer meets a broad `ask` rule.
- Revisit when: an unwanted push, issue or repository change happens without a prompt, or the repository gains
  collaborators or secrets that make outward actions riskier.
