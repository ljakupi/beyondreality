# 0002. Claude Code working setup

- Status: Accepted (merge policy amended by [0003](0003-claude-merges-after-gates.md), permissions by [0006](0006-github-steps-without-prompts.md))
- Date: 2026-11-29

## Context

The plan has Claude Code build the whole app, one GitHub issue at a time, with a human reviewing each PR. We
need instructions that are followed reliably, rules that are enforced rather than hoped for, and a review step
that doesn't share the implementer's blind spots.

## Options considered

1. **One large `CLAUDE.md` holding everything.** Simple, but long files lower adherence and cost context every turn.
2. **Layered setup following Anthropic's Claude Code guidance:** a short `CLAUDE.md`, path-scoped rules,
   skills for repeatable procedures, subagents for isolated work, and hooks plus permission rules for anything
   that must always happen.

## Decision

Option 2:

| Layer | Where | Used for |
| --- | --- | --- |
| Always-loaded instructions | `CLAUDE.md` (under 200 lines) | Purpose, commands, red lines, invariants, workflow |
| Path-scoped rules | `.claude/rules/*.md` with `paths:` | Conventions that matter only in one area (providers, contracts, db, media…) |
| Skills | `.claude/skills/*/SKILL.md` | Procedures: `implement-issue`, `plan-issues`, `new-stage`, `new-provider`, `db-migration`, `write-adr` |
| Subagents | `.claude/agents/*.md` | `reviewer` (read-only, fresh context), `provider-integrator`, `prompt-smith` |
| Hooks | `.claude/settings.json` → `.claude/hooks/*.sh` | Guards for secrets, force-push, `main` and merges; ruff after edits; lint, types and tests before stopping |
| Permissions | `.claude/settings.json` | Allow routine dev commands; ask for push, PR creation and installs; deny secrets and force-push |

Side-effecting skills (`implement-issue`, `plan-issues`) set `disable-model-invocation: true`, so they only run
when a human asks. Hook behaviour is covered by `.claude/hooks/tests/test_hooks.sh`, which runs in CI.

## Consequences

- Good: red lines are enforced by the harness, not just requested. Each issue follows the same loop.
- Bad: hooks are pattern-based and can be bypassed by indirection (for example a script that opens `.env`).
  The Keychain rule and code review remain the real protection.
- Revisit when: Claude Code changes the hook or skill formats, or the guards block legitimate work too often.
