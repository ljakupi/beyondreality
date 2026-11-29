---
name: plan-issues
description: Break IMPLEMENTATION_PLAN.md (or one milestone of it) into small, ordered GitHub issues with acceptance criteria, labels and milestones. Use when the user asks to create the backlog, split a milestone into issues, or "/plan-issues M2".
argument-hint: "[milestone, e.g. M0, or 'all']"
disable-model-invocation: true
---

# Plan GitHub issues for: $ARGUMENTS

Existing issues (don't duplicate them):

!`gh issue list --state all --limit 200 --json number,title,milestone,labels --jq '.[] | "#\(.number) [\(.milestone.title // "-")] \(.title)"' 2>&1 || true`

Existing labels:

!`gh label list --limit 200 --json name --jq '.[].name' 2>&1 || true`

## Procedure

1. List the existing milestones (`gh` has no milestone command, and `gh api` asks for permission, so this is a
   step rather than injected context):
   `gh api repos/{owner}/{repo}/milestones -X GET -f state=all --jq '.[] | "\(.number) \(.title)"'`
2. Read `IMPLEMENTATION_PLAN.md`: the roadmap table, the architecture, data model, stage table and the
   working-method section. Scope is `$ARGUMENTS` (a milestone like `M0`, or `all`).
3. Split each milestone into issues that one Claude Code session can finish and a human can review in about
   15 minutes: roughly 100–400 changed lines, one concern each. A milestone typically becomes 3–8 issues.
   The milestone's own acceptance criteria become the final "milestone acceptance" issue, or the last issue's criteria.
4. Order them so each issue builds on merged work only, and record dependencies explicitly.
5. Write every issue in this shape (the same as `.github/ISSUE_TEMPLATE/task.yml`):

   ```markdown
   ## Goal
   One or two sentences: the outcome, not the implementation.

   ## Context
   Links to plan sections, ADRs, and the contracts or tables involved.

   ## Scope
   - In: …
   - Out: …

   ## Acceptance criteria
   - [ ] Checkable statement, each verifiable by a test or a command (give the command).
   - [ ] `make check` is green.

   ## Depends on
   #N, #M (or "none")

   ## Notes
   Constraints: spend cap, red lines that apply, ADR needed?
   ```

6. Labels: one `type:` label (`feat`, `bug`, `chore`, `docs`, `refactor`, `test` or `spike`; the branch prefix
   follows it, with `type:bug` → `fix/` and `type:spike` → `chore/`), one or more `area:<package>` labels (e.g. `area:providers`), and
   `phase:1`…`phase:4`. Use GitHub milestones named after the plan's milestones, e.g. `M0 Foundations`.
   Work only a human can do (a spike scorecard, an audit submission) is `type:spike`, and its acceptance
   criteria say what the human checks.
7. **Dry run first.** Write the full proposal to `docs/backlog/<scope>.md` (title, labels, milestone,
   dependencies and body for each issue) and show the user a compact table. Wait for approval or edits.
   `docs/backlog/` is git-ignored: it's a local draft, and once the issues exist GitHub is the source of truth.
8. After approval, create missing labels and milestones, then the issues in dependency order, replacing
   placeholder dependency references with the real issue numbers. Use `gh issue create --body-file` with a
   temp file so the Markdown survives intact.
9. Report a table: number, title, milestone, depends on.
