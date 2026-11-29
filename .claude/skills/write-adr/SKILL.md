---
name: write-adr
description: Record an architecture decision as a numbered ADR in docs/adr/. Use when a change picks between real alternatives (library, data model, adapter strategy, contract break, provider choice) or when the user asks to record a decision.
argument-hint: "[decision title]"
---

# Write ADR: $ARGUMENTS

Existing ADRs:

!`ls docs/adr/ 2>/dev/null || echo "(none yet)"`

1. Pick the next number (4 digits). File name: `docs/adr/NNNN-<kebab-title>.md`.
2. Use the template in `docs/adr/0000-template.md`. Keep it to one page: context, the options actually
   considered with their trade-offs, the decision, and its consequences (good and bad, including what would
   make us revisit it).
3. Status is `Accepted` when the user confirmed the decision, otherwise `Proposed`. If it supersedes an ADR,
   set the old one to `Superseded by NNNN` and link both ways.
4. Add a line to the index in `docs/adr/README.md`.
5. Reference the ADR from the code or doc it explains, and from the PR body.
