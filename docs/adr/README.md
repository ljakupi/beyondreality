# Architecture decision records

Write new ones with `/write-adr`. Template: [0000-template.md](0000-template.md).

| # | Decision | Status |
| --- | --- | --- |
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-claude-code-working-setup.md) | Claude Code working setup | Accepted |
| [0003](0003-claude-merges-after-gates.md) | Claude merges its PRs after the gates, with the user confirming | Accepted |
| [0004](0004-database-keys-and-enums.md) | Database keys and enums: bigint identity, check-constrained strings | Accepted |
| [0005](0005-database-password-in-env.md) | The database password may live in `BR_DATABASE_URL` | Accepted |
| [0006](0006-github-steps-without-prompts.md) | GitHub steps run without prompts; only the merge asks | Accepted |
| [0007](0007-ledger-is-the-only-record-of-spending.md) | The cost ledger is the only record of spending (no `spent_usd`) | Accepted |
| [0008](0008-strict-versioned-contracts.md) | Contracts are strict, immutable and state their version | Accepted |
| [0009](0009-edit-plan-transitions-on-the-cut.md) | Edit plan transitions sit on the cut and use clip handles | Accepted |
| [0010](0010-budget-reservations-under-a-production-lock.md) | Reserve each call's estimate in the ledger, under a lock on the production | Accepted |
| [0011](0011-fake-providers-ship-in-the-package.md) | Fake providers ship inside the package | Accepted |
| [0012](0012-numbered-library-folders-linking-into-the-cache.md) | Numbered library folders that link into the shared cache | Accepted |
| [0013](0013-unusable-llm-output-and-live-keychain-access.md) | Unusable LLM output is a failed, uncached call; live tests read the Keychain explicitly | Accepted |
| [0014](0014-anthropic-mappings-as-entries-and-no-refusal-fallbacks.md) | Anthropic structured output sends mappings as entry lists; refusals aren't re-run on another model | Accepted |
| [0015](0015-subscription-calls-cost-notionally-against-the-budget.md) | Subscription calls are recorded at a notional price that counts toward the budget | Accepted |
| [0016](0016-higgsfield-starting-rates-checked-against-estimate.md) | Higgsfield prices are its published starting rates, checked against `/estimate` live | Accepted |
| [0017](0017-doctor-auth-outside-the-pipeline-and-smoke-runs-in-the-dev-ledger.md) | Doctor auth checks skip the call pipeline; live smoke runs record in the dev ledger | Accepted |
| [0018](0018-production-records-folder-number-versioned-artifacts-store-layer.md) | Production records: the folder number on the row, versioned artifact files, a store layer | Accepted |
| [0019](0019-br-run-reuses-the-production-and-skips-saved-stages.md) | `br run` reuses a production by slug and skips stages whose artifact is saved | Accepted |
| [0020](0020-stages-hand-media-to-the-runner-and-narration-holds-fitted-shots.md) | Stages hand media to the runner in `Made`; the narration artifact holds the fitted shots | Accepted |
| [0021](0021-provider-concurrency-in-the-registry-and-fan-outs-send-each-request-once.md) | Provider concurrency lives in the registry; fan-outs send each request once | Accepted |
| [0022](0022-music-gate-checks-the-beds-terms-and-lets-fakes-through-offline.md) | The music gate checks the bed's licence terms, and lets a fake's bed through only offline | Accepted |
| [0023](0023-narration-writes-alignment-files-handed-to-the-runner.md) | Narration writes its alignments as files, handed to the runner as derived files | Accepted |
| [0024](0024-renders-reach-the-library-through-a-runner-scratch-folder.md) | Renders reach the library through a scratch folder the runner owns; the stage, not the editor, measures them | Accepted |
| [0025](0025-br-run-estimates-on-priced-fakes-in-a-rolled-back-rehearsal.md) | `br run` estimates on priced fakes, in a rehearsal that keeps nothing | Accepted |
| [0026](0026-narration-on-multilingual-v2-because-v4-ignores-speed.md) | Narration runs on Eleven Multilingual v2, because Eleven v4 ignores voice speed | Accepted |
| [0027](0027-visuals-on-kling-image-4-and-kling-4-with-per-model-request-bodies.md) | Visuals on Kling Image 4.0 and Kling 4.0 at 1080p, each Higgsfield model with its own request body | Accepted |
| [0028](0028-master-at-24-fps-the-clip-models-rate.md) | The master is rendered at 24 fps, the clip models' own rate | Accepted |
| [0029](0029-storyboard-2-0-directs-motion-and-one-film-style.md) | Storyboard 2.0: each shot directs its motion, and the film has one style | Accepted |
| [0030](0030-channel-look-in-the-brand-bible-and-cinema-still-prompts.md) | The channel's look lives in the brand bible, and keyframe prompts read as cinema stills | Accepted (amended by #173) |
| [0031](0031-reference-images-and-end-frames-on-higgsfield.md) | Reference images and end frames on Higgsfield; Seedance 2.5 added, Cinema Studio left out | Accepted |
| [0032](0032-named-looks-a-keyframes-stage-and-stop-after.md) | Named looks in the brand bible, a keyframes stage of its own, and `br run --stop-after` | Accepted |
| [0033](0033-painterly-matte-is-the-channels-look.md) | Painterly matte is the channel's look, guided by a subject-free style swatch | Accepted |
| [0034](0034-no-topic-specific-instructions-and-per-film-visual-notes.md) | No topic-specific instructions; each film works out its own visual notes | Accepted |
| [0035](0035-recurring-subjects-get-a-reference-still.md) | Recurring subjects get a reference still, sent with every shot that lists them | Accepted (amended by 0037) |
| [0036](0036-painted-close-shots-wording-look-exclusions-and-no-micro-detail.md) | Painted close shots: the look's wording, its own exclusions, and shots without micro-detail | Accepted |
| [0037](0037-subject-references-only-for-living-beings-whose-identity-drifts.md) | Subject reference stills only for living beings whose identity drifts | Accepted |
