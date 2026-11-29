---
name: implement-issue
description: Implement one GitHub issue end to end — branch, plan, test-first implementation, checks, independent review, commit and PR. Use when the user says "implement issue N", "work on #N" or "/implement-issue N".
argument-hint: "[issue-number]"
arguments: [issue]
disable-model-invocation: true
allowed-tools: Bash(gh issue view *), Bash(git status *)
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

### 7. Ship

- `git push -u origin HEAD`, then `gh pr create --base main --title "<type>: <summary> (#$issue)"` with this body:
  summary, `Closes #$issue`, an acceptance-criteria checklist with the evidence for each, test results,
  the reviewer verdict and any findings left open, follow-ups, and the PR attribution line.
- Don't merge. Report the PR link and anything the user must check by hand (for example a live smoke test).
