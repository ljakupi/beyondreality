# 0001. Record architecture decisions

- Status: Accepted
- Date: 2026-11-29

## Context

Claude Code writes most of the code, across many short sessions with fresh context. Decisions made in one
session are invisible to the next unless they are written down where every session looks.

## Options considered

1. **Decisions in PR descriptions only.** Cheap, but hard to find and easy to contradict later.
2. **Lightweight ADRs in `docs/adr/`** (Michael Nygard's format), linked from code and PRs.

## Decision

We keep ADRs in `docs/adr/NNNN-title.md`, written with the `/write-adr` skill, indexed in `docs/adr/README.md`.
Any change that picks between real alternatives, breaks a contract, or departs from `docs/ARCHITECTURE.md`
needs one.

## Consequences

- Good: new sessions and the reviewer agent can check changes against recorded intent.
- Bad: a little writing overhead per decision.
- Revisit when: ADRs stop being read (the reviewer never cites them).
