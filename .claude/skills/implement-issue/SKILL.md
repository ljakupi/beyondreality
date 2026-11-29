---
name: implement-issue
description: Implement one GitHub issue end to end — branch, plan, test-first implementation, checks, independent review, PR, CI, confirmed squash-merge and close-out. Use when the user says "implement issue N", "work on #N" or "/implement-issue N".
argument-hint: "[issue-number]"
arguments: [issue]
disable-model-invocation: true
---

# Implement issue #$issue

## Issue

!`gh issue view $issue --comments 2>&1 || echo "Could not load issue $issue. Check the number and gh auth."`

## Repository state

!`git status --short --branch 2>&1 || true`

## Procedure

Work through these phases in order. Don't skip one because the change looks small.

### 1. Understand

- Restate the goal and list the acceptance criteria from the issue verbatim. If the issue has none, or they
  can't be checked by a command or a test, stop and ask the user to sharpen them.
- Read `CLAUDE.md`, `docs/ARCHITECTURE.md`, the ADRs the area touches, and the existing code you'll change.
  Check the issue's "Depends on" list: if a dependency isn't merged, stop and say so.

### 2. Branch

- The working tree must be clean. If it isn't, stop and ask what to do with the changes.
- `git switch main && git pull --ff-only`, then `git switch -c <type>/$issue-<short-slug>`, where `<type>` is
  `feat`, `fix`, `refactor`, `docs`, `test` or `chore`, taken from the issue's `type:` label
  (`type:bug` → `fix`, `type:spike` → `chore`).

### 3. Plan, then wait

Present a short plan and **wait for the user to approve it** before writing code:
- files to create or change, and why each one
- contracts, tables or migrations affected
- the tests that will prove each acceptance criterion
- anything that needs an ADR, any new dependency (with a reason), and anything out of scope you noticed

### 4. Build, test-first

- For each acceptance criterion: write a failing test, make it pass, then refactor. Keep commits small and
  logical (Conventional Commits, `Refs #$issue` in the body).
- Use `/new-stage`, `/new-provider` and `/db-migration` when the work matches them. Delegate a provider adapter
  to the `provider-integrator` agent and prompt work to the `prompt-smith` agent when it's a sizeable piece.
- Never make paid API calls. If an acceptance criterion needs a live run, prepare it and ask the user to run it.
- Stay inside the issue's scope. Note follow-ups instead of doing them.

### 5. Verify

- Run `make check` and show its real output. Run every acceptance command the issue lists, unless it costs money.
- Update docs the change affects (`docs/ARCHITECTURE.md`, README, `CLAUDE.md` commands). Write an ADR with
  `/write-adr` for any decision a future reader would question.

### 6. Independent review

- Ask the `reviewer` agent to review `git diff main...HEAD` against issue #$issue. Pass it the issue number and
  the base branch.
- Fix every blocker and major finding. For anything you decide not to fix, record the reason for the PR body.
  If you changed code, run `make check` again.
- Note the commit the reviewer approved (`git rev-parse HEAD` once its verdict is APPROVE). It's the
  `<reviewed-sha>` that phases 8 and 10 use.

### 7. Open the PR

- `git push -u origin HEAD`, then `gh pr create --base main --title "<type>: <summary> (#$issue)"` with this body:
  summary, `Closes #$issue`, an acceptance-criteria checklist with the evidence for each, test results,
  the reviewer verdict and any findings left open, follow-ups, and the PR attribution line.
- Write commit messages, PR bodies and comments to a file and pass them with `-F` / `--body-file`. The guard hook
  scans the whole command line, so a merge command quoted inline in a message can trigger it.

### 8. PR review

- Wait for CI: `gh pr checks <pr> --watch`. Right after a push it can report "no checks" before the workflows
  register; if it does, wait about 15 seconds and run it again. If a check fails, read the log
  (`gh run view <run> --log-failed`), fix it, push a new commit and wait again. Never bypass a check.
- Read all feedback on the PR, not only top-level comments:
  - comments and review bodies: `gh pr view <pr> --json comments,reviews,latestReviews`
  - inline review threads and whether each is resolved (the user usually leaves inline comments, because
    GitHub won't let them request changes on a PR opened from their own account):
    `gh api graphql -F owner='{owner}' -F repo='{repo}' -F pr=<pr> -f query='query($owner:String!,$repo:String!,$pr:Int!){repository(owner:$owner,name:$repo){pullRequest(number:$pr){reviewThreads(first:100){nodes{isResolved path line comments(first:20){nodes{author{login} body}}}}}}}'`
  Address each item with a commit or a reply. Unresolved human feedback blocks the merge.
- If you pushed code since the reviewer approved, ask the `reviewer` agent to review the new commits
  (`git diff <reviewed-sha>...HEAD`), fix any new blocker or major finding, and update `<reviewed-sha>`.

### 9. Human-only checks

- List the acceptance criteria that only the user can verify: live runs that cost money, a manual import into
  another app, an external submission, anything marked "the user runs" or "checked by you".
- If there are any, stop and ask the user in the question dialog (AskUserQuestion): name each check, the exact
  command or action and its cost cap, and offer "done, passed", "done, failed" and "skip for now". Merge only
  when every one is confirmed as passed. If one failed, fix it and go back to phase 8. If the user skips, leave
  the PR open and report what's pending. The dialog takes at most 4 questions, so use more than one round when
  there are more checks.

### 10. Merge

Merge only when all of these hold. Check each one rather than assuming it:

- every CI check on the PR is green (`gh pr checks <pr>`)
- the reviewer verdict is APPROVE, with no blocker or major finding left open
- every acceptance criterion in the PR body is ticked with its evidence (update the body with `gh pr edit --body-file`)
- no unresolved human review thread, comment or request for changes (phase 8's queries)
- `gh pr view <pr> --json mergeable,mergeStateStatus,headRefOid` shows `mergeable` = `MERGEABLE`,
  `mergeStateStatus` = `CLEAN` and `headRefOid` = `<reviewed-sha>`. If GitHub reports `UNKNOWN`, wait a few
  seconds and ask again.

Then squash-merge. The guard hook asks the user to confirm every merge. That confirmation is the human gate, so
never try to get around it: no `--admin`, no `--auto`, no merging through `gh api`. `--match-head-commit` makes
the merge fail if anything was pushed after the review.

```bash
gh pr merge <pr> --squash --delete-branch --match-head-commit <reviewed-sha> \
  --subject "<type>: <summary> (#$issue)" \
  --body-file <file>   # "Closes #$issue", a blank line, then the commit attribution line if one is configured
```

If the user declines the merge, stop and ask what to change.

### 11. Close out

- Check that the issue closed (`gh issue view $issue --json state`). If `Closes #$issue` didn't close it, close it
  with `gh issue close $issue --reason completed`.
- Comment on the issue (`gh issue comment $issue --body-file <file>`): the PR link, each acceptance criterion with
  its evidence, the reviewer verdict, and follow-ups (with issue numbers if you filed any).
- Sync locally: `git switch main && git pull --ff-only`. `--delete-branch` normally removes the local branch too.
  If `git branch --list <branch>` still shows it, delete it with `git branch -D <branch>` (after a squash merge
  git doesn't see it as merged).
- Milestone: get its number and title with `gh issue view $issue --json milestone --jq .milestone`. If
  `gh issue list --milestone "<title>" --state open --json number --jq length` returns 0, close it with
  `gh api -X PATCH repos/{owner}/{repo}/milestones/<number> -f state=closed`.
- Report: the PR and merge commit, the issue state, whether the milestone closed, and the next issue whose
  dependencies are now all merged.
