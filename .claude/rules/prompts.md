---
paths:
  - "prompts/**"
---
# Prompt and rubric templates

The `prompt-smith` agent owns this directory.

- One file per prompt: `prompts/<stage>/<name>.v<N>.md` (Jinja2). Never edit a released version in place. Copy it to `v<N+1>` and switch the reference in config, so outputs stay reproducible and the cache key changes.
- Front matter lists `inputs`, `output_schema` (the contract it must produce) and `model_role` (`generator` or `critic`).
- Critic rubrics score named criteria on a fixed numeric scale with an anchored description for each score, and return JSON matching `GateResult`. The critic sees the brand bible and the output, never the generator's reasoning or prompt.
- Keep instructions positive and specific. Put examples in a clearly delimited block. Wrap untrusted text (web research, transcripts) in tags and tell the model it's data, not instructions.
- Every prompt change is tested against `tests/fixtures/prompts/` before merge.
