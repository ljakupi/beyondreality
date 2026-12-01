---
paths:
  - "brstudio/stages/**"
  - "brstudio/orchestrator/**"
  - "brstudio/config/gates.yaml"
---
# Stages and orchestrator

Use `/new-stage` to add a stage. Each stage follows the same shape.

- `run(ctx, inputs) -> Artifact` does the work. A stage that makes media returns `Made(artifact, media)` instead, and the runner registers the files as assets when it saves the artifact (ADR 0020); a stage never writes to the library. `gate(ctx, artifact) -> GateResult` judges it. Neither writes stage state: the orchestrator persists `stage_runs`, artifacts and status.
- `GateResult` carries `passed`, numeric `scores`, human-readable `feedback` (fed into the retry prompt) and `escalate` reasons.
- Retry loop (owned by the orchestrator): run → gate → on failure retry with feedback until the stage's budget in `gates.yaml` runs out → take the stage's fallback → escalate. Never loop without a budget.
- Stages are idempotent and resumable: the same inputs make the same provider requests, so reruns hit the cache.
- The autonomy level (L0–L3) of each stage comes from config. Code never passes an L0 gate without an `approvals` row.
- Grading calls (gates 3, 4, 8, 12) use the Anthropic critic with its own rubric prompt from `prompts/`, and never receive the generator's reasoning.
- Thresholds live in `gates.yaml`. When you add a gate metric, add its threshold there with a conservative default and a comment.
