---
name: new-stage
description: Scaffold or extend a pipeline stage in brstudio/stages/ — contract, run(), gate(), gate thresholds, prompts, fakes and tests — following the project's stage pattern. Use whenever you add a new stage (research, script, storyboard, narration, visuals, QC, etc.) or rework an existing stage's gate.
argument-hint: "[stage-name]"
---

# New stage: $ARGUMENTS

Every stage is built the same way, so the tenth is as solid as the first. If a stage already exists, copy its
structure rather than inventing a new one.

## Checklist

1. **Find its row** in the stage table in `IMPLEMENTATION_PLAN.md`: what it produces, its gate, its failure action
   and its autonomy level. Those four things are the spec.
2. **Contract** (`brstudio/contracts/<artifact>.py`): the output artifact as a frozen Pydantic model with
   `schema_version`, field descriptions and validators. Add a valid sample in
   `brstudio/contracts/samples/<kind>.json` and an invalid fixture in `tests/fixtures/contracts/`, then run
   `make schemas`. See `.claude/rules/contracts.md`.
3. **Stage module** (`brstudio/stages/<name>.py`):
   - `async def run(ctx: StageContext, inputs: <Inputs>) -> <Artifact>` (or `Made[<Artifact>]` when it makes
     media: the runner registers those files as assets with the artifact, ADR 0020): does the work through injected
     providers only. Includes the previous gate's `feedback` in the prompt when `ctx.attempt > 1`.
   - `async def gate(ctx: StageContext, artifact: <Artifact>) -> GateResult`: deterministic checks first
     (schema, lengths, coverage, durations), then the critic call if the gate needs judgement. The critic is
     the Anthropic provider with a rubric from `prompts/`. It never sees the generator's reasoning.
   - `fallback(...)`, if the stage table defines one (for example motion-on-still for visuals).
   - No database or filesystem writes outside `ctx` helpers. The orchestrator persists results.
4. **Config:** add the stage's thresholds, retry budget and autonomy level to `brstudio/config/gates.yaml`, with
   conservative defaults and a comment per threshold.
5. **Prompts:** generator and critic templates in `prompts/<name>/`. Hand off to `prompt-smith` if they are
   substantial.
6. **Register** the stage in the orchestrator's stage list, with its inputs wired from upstream artifacts.
7. **Tests** (`tests/stages/test_<name>.py`), all offline with fake providers:
   - `run` produces a schema-valid artifact from fixture inputs.
   - `gate` passes a good fixture and fails each kind of bad one, with useful feedback.
   - A retry includes the previous feedback in the request.
   - Running twice with the same inputs makes identical provider requests (cache hits).
   - Budget exhaustion leads to the fallback, and then to escalation.
8. **Docs:** update the stage section of `docs/ARCHITECTURE.md` if the behaviour differs from the plan.
