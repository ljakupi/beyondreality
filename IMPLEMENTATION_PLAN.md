# Beyond Reality — Implementation Plan

Nov 29, 2026

## Summary

We build **Beyond Reality Studio** (`brstudio`), a local Python app that runs a documentary from idea to an approved, published YouTube video. One human gate sits at the end, and the app runs every other stage on its own. It doesn't edit video itself. It orchestrates AI providers, keeps state in PostgreSQL, writes a vendor-neutral `edit_plan.json`, and hands assembly to an editing engine behind an adapter. Premiere Pro is preferred, and FFmpeg is the guaranteed fallback.

The plan has three ideas at its core:

- **Contracts first.** Every stage reads and writes typed, versioned artifacts (Pydantic models persisted to Postgres and disk). Stages can be rerun, swapped or improved independently.
- **Automated gates instead of human checkpoints.** Each stage ends in a machine-checked quality gate with a retry budget. A stage escalates to the human only when its budget runs out. The final review is the only *required* stop.
- **The FFmpeg path ships first.** We prove the full loop end to end with FFmpeg assembly in Phase 1, then add Premiere as an upgrade. The pipeline never depends on an integration that is still maturing.

**How to use this plan.** Each milestone in the roadmap is sized as one or a few Claude Code sessions. It comes with acceptance criteria and a starter prompt. Work through them in order, and review against the criteria before moving on (that's the Discernment step below).

## The 4D framework applied

The framework works on two levels here. It shapes how *we* use Claude Code to build the app, and it is also built *into* the app, because the pipeline itself delegates to AI models.

| D | Building the app with Claude Code | Inside the running pipeline |
| --- | --- | --- |
| **Delegation**: what AI does, what humans do | Claude Code writes all code, tests, migrations and docs. You own product decisions, API accounts and budgets, plus anything legal (platform terms, monetization). | Each stage has an explicit *autonomy level* (below). AI agents run research, writing, prompting, generation, assembly and QC. The human owns the final publish decision and sets the editorial guidelines. |
| **Description**: telling AI clearly what you want | `CLAUDE.md`, an architecture doc, Pydantic schemas and per-milestone prompts with acceptance criteria. Plan mode before each milestone. | Versioned prompt templates in `prompts/`, a `brand_bible.yaml` (voice, look, pacing, banned claims) and JSON-schema structured outputs for every LLM call. |
| **Discernment**: judging AI output critically | Tests, type checks and lint as hooks. You review each milestone against its criteria. A fresh-context review subagent reads every PR-sized change. | Automated gates at every stage: fact-check against sources, vision-model scoring of every shot, FFprobe technical checks, loudness and caption sync checks. A separate *critic* model never grades its own output. |
| **Diligence**: owning the result | Secrets kept out of git (macOS Keychain), cost caps in code, a dry-run mode, and no publishing without an approval record. | A rights and licence ledger per asset, AI-disclosure flags set automatically on upload, a citations file per video, a full audit log, and human sign-off before publishing. |

### Autonomy levels per stage

We use these levels to make "minimal supervision" concrete. Every stage starts at the level shown and can only be raised once the gate metrics in Phase 3 justify it.

- **L3 Autonomous**: runs and self-corrects. The human sees it only in the final review.
- **L2 Autonomous with escalation**: runs on its own and pings the human only if its gate fails after its retry budget.
- **L1 Notify**: runs, then posts a summary the human can veto within a time window.
- **L0 Human gate**: blocks until a human approves. Used only for **Publish**.

## Integration landscape (checked 29 Nov 2026)

Two of these change the plan. First, unattended Premiere automation today depends on **community** MCP bridges, so FFmpeg assembly must work on its own. Second, YouTube and TikTok keep API uploads **private** until each app passes an audit, so applications have to start in Phase 1.

| Integration | Current state | What it means for us |
| --- | --- | --- |
| **Adobe native local MCP** (Premiere, After Effects) | A preview only. There's no public installer, and a private beta is targeted for early 2027 ([Cutsio](https://cutsio.com/blog/premiere-pro-mcp-connect-claude)). | Not a dependency. Re-evaluate when the beta opens. |
| **Adobe for creativity connector** (hosted, in Claude) | Launched April 2026 with 50+ tools across Photoshop, Premiere, Firefly and Express ([Adobe blog](https://blog.adobe.com/en/publish/2026/04/28/adobe-for-creativity-connector)). It can't open or read a local Premiere project or timeline ([Cutsio](https://cutsio.com/blog/premiere-pro-mcp-connect-claude), [Adobe community](https://community.adobe.com/feature-requests-730/claude-colour-grade-and-video-edit-directly-in-premier-pro-1653633)). | Useful for thumbnails and resizing, but not for timeline assembly. |
| **Community Premiere MCP servers** | Several are active, such as [hetpatel-11/Adobe_Premiere_Pro_MCP](https://github.com/hetpatel-11/Adobe_Premiere_Pro_MCP) (CEP panel bridge, npm package) and [prmcp](https://glama.ai/mcp/servers/zahediamrei/prmcp) (162 tools, Claude Code skill). They connect over a local CEP or UXP bridge. Risks include version breakage, silent failures and unreliable undo. | Phase 1 spike: score two of them against a fixed test (below). Run them only on project copies, localhost-only, behind our adapter. |
| **Higgsfield API** | Self-serve and pay-as-you-go in USD, with 50+ image and video models (Kling, Seedance, Wan, MiniMax, Soul) behind one key ([Higgsfield](https://higgsfield.ai/blog/higgsfield-api)). Requests are async: submit, then poll ([docs](https://docs.higgsfield.ai/docs/index.md)). | One provider adapter covers most models. Per-second pricing feeds the cost router. |
| **ElevenLabs** | Covers TTS, a [Forced Alignment API](https://elevenlabs.io/docs/api-reference/forced-alignment/create.md) (word-level timestamps), and the [Music API](https://elevenlabs.io/music-api), which is cleared for broad commercial use on paid plans (film and TV rights need Enterprise). | One vendor for narration, music, SFX and caption timing. Check the music terms for YouTube use. |
| **OpenAI Responses API** | Hosted `web_search` tool plus JSON-schema structured outputs ([docs](https://developers.openai.com/api/docs/guides/tools-web-search)). | Research and script calls get cited sources and typed output. Model IDs stay in config, never in code. |
| **YouTube Data API** | Default 100 `videos.insert` calls a day. Uploads from unverified projects are locked to private until the project passes a compliance audit ([quota](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits), [videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert)). | Apply for the audit in Phase 1. Upload as *private* and flip to public only after human approval, which fits our gate anyway. |
| **YouTube AI policy** | Realistic AI content must be disclosed with the *AI use* setting ([YouTube Help](https://support.google.com/youtube/answer/14328491)). Since 16 July 2026, generic or repetitive mass-produced AI videos face monetization limits ([TechRepublic](https://techrepublic.com/article/news-youtube-ai-video-monetization-rules)). | Disclosure is always set. Originality is a QC criterion, not a nice-to-have, and we watch for template sameness across videos. |
| **TikTok Content Posting API** | Unaudited clients post only to private accounts, with up to 5 posting users per 24 hours ([guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines)). | Apply for the audit early. Until it passes, export shorts and upload them by hand. |
| **Instagram and Facebook Reels** | Not verified for this plan. | Open item: check Meta Graph API Reels publishing in Phase 2. |

## Architecture

One local Python process orchestrates everything. Only generation calls leave the laptop, and editors plug in behind `edit_plan.json`.

```mermaid
flowchart LR
    subgraph Cloud["Cloud AI providers"]
        GPT["OpenAI GPT<br/>research, scripts"]
        CL["Claude<br/>critic, editor agent"]
        HF["Higgsfield<br/>images, video clips"]
        EL["ElevenLabs<br/>voice, music, SFX"]
    end
    subgraph Core["brstudio (local Mac)"]
        OR["Orchestrator<br/>16 stages, gates, retries"]
        AD["Provider adapters<br/>cache, cost ledger, budgets"]
        LIB["Asset library<br/>media files on disk"]
        PG[("PostgreSQL<br/>state, lineage, metrics")]
    end
    subgraph Edit["Editing"]
        EP["edit_plan.json<br/>read by each editor"]
        FF["FFmpeg<br/>default renderer"]
        PR["Premiere Pro<br/>XML import or MCP"]
    end
    subgraph Release["Release"]
        RV["Review app<br/>the one human gate"]
        YT["YouTube<br/>private, then public"]
        SH["Shorts platforms<br/>TikTok, Reels"]
    end
    AD <-->|APIs| Cloud
    OR -->|writes| EP
    EP --> FF
    EP --> PR
    FF -->|renders| RV
    PR -->|renders| RV
    RV -->|approved| YT
    RV -->|approved| SH
    YT -->|daily metrics| PG
    SH -->|daily metrics| PG
```

Read it left to right. The orchestrator calls cloud providers through adapters that cache and cost every request, then writes the edit plan. An editor renders it, and the master goes to review. Metrics from published videos flow back into Postgres and shape the next ideas.

### Repository layout

```text
brstudio/
  cli.py            # `br` commands (Typer): run, resume, doctor, review, publish
  config/           # settings, gates.yaml, models.yaml (model registry + prices)
  contracts/        # Pydantic models -> JSON Schemas (dossier, script, storyboard, edit_plan, qc_report)
  orchestrator/     # state machine, stage runner, retry budgets, escalation
  stages/           # one module per stage, each exposing run() and gate()
  providers/        # openai, anthropic, elevenlabs, higgsfield + cache + cost ledger
  editors/          # ffmpeg/, timeline_export/, premiere_mcp/
  media/            # ffprobe checks, loudness, frame sampling, reframing
  publish/          # youtube, tiktok, meta
  analytics/        # metrics pull + backlog re-ranking
  review/           # FastAPI + HTMX review app
  db/               # SQLAlchemy models, Alembic migrations
prompts/            # versioned prompt and rubric templates
brand/              # brand_bible.yaml, LUTs, fonts, title templates, style references
library/            # generated media (git-ignored)
tests/  docs/  .claude/
```

### Technology choices

| Concern | Choice | Why |
| --- | --- | --- |
| Language | Python 3.12 with `uv` | Best FFmpeg, OTIO, data and provider SDK support |
| Orchestration | Own state machine on Postgres | Local-first and resumable, with no Airflow or n8n to run |
| Concurrency | `asyncio` + `httpx` | Most provider calls are submit-then-poll, so many run in parallel cheaply |
| Database | PostgreSQL via Homebrew, SQLAlchemy 2, Alembic | Matches the brief, easy to back up, migrations owned by Claude Code |
| Contracts | Pydantic v2 + exported JSON Schema | One source of truth for LLM structured outputs, the database and the files |
| Media | FFmpeg / FFprobe wrappers, OpenTimelineIO | Deterministic processing, plus timeline export to Premiere |
| Review UI | FastAPI + HTMX, served locally | A small surface with no front-end build |
| Alerts | Email or a chat webhook | Escalations reach you without watching a terminal |

## Data model

Postgres holds state, lineage and money. The filesystem holds media. Every row that points at a file stores its path *and* a SHA-256 hash, so the library can be audited and deduplicated. Migrations use Alembic, and Claude Code writes them along with the models.

| Table | Purpose | Key columns |
| --- | --- | --- |
| `ideas` | Ranked content backlog | `title`, `pillar` (science, future, history), `score`, `signals` jsonb, `status` |
| `productions` | One documentary (or short) in flight | `idea_id`, `slug`, `format`, `target_minutes`, `state`, `budget_usd`, `spent_usd` |
| `stage_runs` | Every attempt of every stage | `production_id`, `stage`, `attempt`, `status`, `gate_result` jsonb, `cost_usd`, `error` |
| `artifacts` | Versioned structured outputs (dossier, script, storyboard, edit plan, QC report) | `kind`, `version`, `schema_version`, `path`, `sha256` |
| `claims` | Every factual claim in a script | `text`, `verdict` (supported, contested, removed), `sources` jsonb, `confidence` |
| `shots` | Storyboard units | `scene_ref`, `order`, `duration_s`, `prompt`, `selected_asset_id`, `status` |
| `assets` | Every generated or derived media file | `kind`, `provider`, `model`, `prompt`, `params` jsonb, `path`, `sha256`, `duration_s`, `resolution`, `qc_score`, `licence_id` |
| `licences` | Provider terms captured at generation time | `provider`, `terms_url`, `terms_version`, `commercial_ok`, `captured_at` |
| `provider_calls` | Cost ledger and idempotency cache | `provider`, `model`, `request_hash`, `cost_usd`, `latency_ms`, `status` |
| `approvals` | The human gate | `production_id`, `decision`, `notes`, `decided_at` |
| `publications` | Per-platform uploads | `platform`, `external_id`, `privacy`, `published_at`, `metadata` jsonb |
| `metrics_daily` | Analytics pulled back in | `publication_id`, `date`, `views`, `watch_hours`, `avg_view_s`, `ctr`, `retention` jsonb, `revenue_usd` |

The filesystem mirrors this layout: `library/NNNN-<slug>/{research,script,storyboard,images,video,audio,edit,renders,publish}/`. A content-addressed `library/_cache/` holds every provider response keyed by `request_hash`. A rerun never pays twice for the same prompt.

## Pipeline stages and quality gates

There are 16 stages. Each one reads typed inputs, writes a versioned artifact and ends in a gate. If the gate fails, the stage retries with the gate's feedback in the prompt. Once the retry budget is used up, it takes its fallback, and only then escalates. Thresholds live in `config/gates.yaml` and start conservative.

| # | Stage | Produces | Automated gate | On failure | Level |
| --- | --- | --- | --- | --- | --- |
| 1 | Trend intelligence | Scored `ideas` | Not a duplicate of the backlog or published videos. Pillar mix stays within ±10% of 40/35/25. | Drop the idea | L3 |
| 2 | Research | Dossier: claims plus cited sources | Every key claim has 2+ independent sources from the allowed domain tiers | Research again with a narrower query | L2 |
| 3 | Script | Chapters, narration and hook | Critic-model rubric (hook in the first 15 s, pacing, clarity, originality) at or above threshold. Length within ±10% of target. Every claim links to a `claims` row. | Rewrite with the critique, up to 3 times | L2 |
| 4 | Fact-check | Claim verdicts | A different model re-verifies each claim. No *contested* claim is left in the narration. | Soften or cut the line, then re-gate the script | L2 |
| 5 | Packaging | 10 titles, description and 3 thumbnail concepts | Title length and banned-word list. Thumbnail concept matches the brand bible. | Regenerate | L3 |
| 6 | Storyboard | Scenes, shots, prompts, camera and atmosphere | Schema-valid. Every narration line is covered. Shot durations fit each provider's clip limits. | Regenerate the failing scenes | L3 |
| 7 | Narration | Voice per chapter plus word timestamps (forced alignment) | No clipping. Alignment loss under threshold. Duration within ±5% of the storyboard. | Re-synthesize the chapter | L3 |
| 8 | Visual generation | Keyframe image, then image-to-video per shot | Vision-model score for prompt adherence, artifacts, stray text or watermarks, and style consistency. FFprobe spec check. | Up to 3 retries, then a fallback model, then a motion-on-still fallback | L2 |
| 9 | Music and SFX | Chapter beds and spot effects | Duration and loudness in range. Licence row captured. | Regenerate | L3 |
| 10 | Edit plan | `edit_plan.json` | Schema-valid. No gaps or overlaps on the timeline. Every asset exists and its hash matches. | Treated as a bug: fail loudly | L3 |
| 11 | Assembly | Master render (16:9) | FFprobe: resolution, fps and duration. Integrated loudness on our target. Caption drift under 100 ms. | Retry with the adapter, then the FFmpeg fallback | L2 |
| 12 | QC | QC report | Sampled-frame vision review. Speech-to-text transcript diffed against the script. Rights ledger complete. Similarity to our past videos under threshold. AI-disclosure flag set. | Regenerate the flagged shots, then reassemble | L2 |
| 13 | Shorts | 3–5 vertical cuts | A hook in the first 2 s. Reframe crop keeps the subject (vision check). | Pick the next candidate segment | L3 |
| 14 | **Review** | Approval record | **Human**: watch the master and shorts and read the QC report. Approve, or reject with notes. | Notes become targeted reruns (per shot, line or title) | **L0** |
| 15 | Publish | Uploads (private, then scheduled public) | Approval record exists. Metadata and disclosure set. | Retry. Alert after 3 failures. | L3 |
| 16 | Analytics | `metrics_daily` | Daily pull succeeds | Retry the next day | L3 |

**Discernment rule:** the model that grades an output is never the one that produced it. Gates 3, 4, 8 and 12 use a separate critic call (Claude) with its own rubric prompt. The critic sees the brand bible but never the generator's reasoning.

## Edit plan contract and editing adapters

`edit_plan.json` is the single contract between the pipeline and any editor. It's generated *deterministically* by code from the storyboard, the narration timestamps and the selected assets. No LLM writes it directly, so it is always valid and reproducible. A JSON Schema (`schemas/edit_plan.v1.json`) is exported from the Pydantic model and checked at gate 10.

```json
{
  "schema_version": "1.0",
  "production": {"slug": "earth-rings", "title": "What If Earth Had Rings Like Saturn?", "fps": 30, "resolution": [1920, 1080]},
  "brand": {"lut": "brand/br_cinematic.cube", "title_style": "br_title_v1", "loudness_lufs": -14},
  "tracks": {
    "V1": [{"id": "sh_0001", "asset": "video/sh_0001_v2.mp4", "sha256": "…", "in": 0.0, "out": 4.2, "at": 0.0,
            "motion": "slow_push_in", "transition_out": {"type": "crossfade", "dur": 0.5}}],
    "A1_narration": [{"asset": "audio/ch01.wav", "at": 0.0, "words": "audio/ch01.align.json"}],
    "A2_music": [{"asset": "audio/music_ch01.wav", "at": 0.0, "duck_under": "A1_narration", "duck_db": -12}],
    "A3_sfx": [],
    "T1_titles": [{"text": "Chapter 1 — The Day the Sky Changed", "at": 12.0, "dur": 3.0, "style": "chapter"}]
  },
  "captions": {"source": "audio/full.align.json", "burn_in": false, "sidecar": "srt"},
  "chapters": [{"title": "The Day the Sky Changed", "at": 0.0}],
  "exports": [{"name": "master", "codec": "h264", "container": "mp4", "aspect": "16:9"},
              {"name": "short_01", "from": 132.0, "to": 181.0, "aspect": "9:16", "reframe": "subject_track"}]
}
```

Every editor implements the same small interface:

```python
class EditorAdapter(Protocol):
    name: str
    def capabilities(self) -> set[Capability]: ...      # e.g. LUT, XFADE, TITLES, REFRAME
    def build(self, plan: EditPlan, workdir: Path) -> BuildResult: ...   # project or filtergraph
    def render(self, build: BuildResult, export: Export) -> Path: ...
```

| Adapter | When | How it works | Trade-off |
| --- | --- | --- | --- |
| **FFmpegAdapter** | Phase 1, always available | Compiles the plan into one filtergraph (`xfade`, `zoompan`, LUT, `sidechaincompress` ducking, `loudnorm`). | Fully unattended and deterministic, but no editable project. |
| **TimelineExportAdapter** | Phase 2 | Writes the plan as OpenTimelineIO, then exports FCP XML that Premiere can import. | Gives a human an editable Premiere project without live automation. |
| **PremiereMCPAdapter** | Phase 2, if the spike passes | A Claude agent (via the Claude Agent SDK) gets the plan plus a community Premiere MCP server, builds the sequence from a brand template project, and exports through Media Encoder. FFprobe validates the output. | Pro finishing and editable results, but the most fragile. Runs on a project *copy* and falls back to FFmpeg on any failure. |

**Premiere spike scorecard (Phase 1).** Feed each candidate MCP server the same one-minute test plan: 12 shots, narration, music, 2 transitions, chapter titles, captions, LUT and export. Score it on six points:

1. Operations that succeed without manual clicks.
2. A full run with no modal dialogs (unattended).
3. Project saves and reopens identically.
4. Render completes through Media Encoder.
5. Two runs produce the same timeline.
6. Wall-clock time.

Pass mark: all six on 3 consecutive runs. Otherwise Premiere stays as the import-only finishing tool and FFmpeg remains the main renderer.

## Per-video budget ($20)

At $20 a documentary, generated video is the scarce resource. That buys about 2.5 minutes of AI video per film. The rest is built from still images with programmatic camera moves (slow push-ins and pans), and the cost router enforces this split shot by shot.

| Line item (10-minute film) | Assumption | Est. cost |
| --- | --- | --- |
| Video clips | 150 s at $0.042/s (Kling 2.5 on Higgsfield), ×1.5 for regenerations | $9.45 |
| Stills for camera-move shots | 90 shots × 3 candidates at $0.0032 (Soul Cinema) | $0.86 |
| LLM: research, script, storyboard, Claude critic, vision QC | Estimate until M3 measures it | $3–4 |
| Narration, music, SFX | Covered by the ElevenLabs monthly plan | $0 marginal |
| Reserve | Hero-shot upgrades and failed jobs | ~$5 |
| **Total** | | **≤ $20** |

Prices are [Higgsfield API list prices](https://higgsfield.ai/blog/higgsfield-api). They may vary by resolution and change over time. M2 records the real cost of every call, and M3's cost report replaces these estimates.

Rules enforced in code:

- **Shot tiers.** *Hero* shots use a premium model and take at most 10% of runtime. *Motion* shots use the budget model. *Still* shots are camera moves on a generated image.
- **Pre-call check.** No paid call starts if it would push the production over budget.
- **90% stop.** At 90% spent, the running stage pauses and escalates to you.
- **Fixed video seconds.** A 15-minute film gets the same budget and the same video seconds, so its share of AI video falls. Watch retention on longer films.

## Roadmap

Phase 1 ends when one command turns a topic into a 90-second rendered teaser. Phase 2 ends when video #1 of the roadmap is published with exactly one human action. Each milestone below is one to three Claude Code sessions, and none starts until the previous one meets its acceptance criteria.

| Milestone | Scope | Acceptance criteria |
| --- | --- | --- |
| **Phase 1: Proof of concept** | | |
| M0 Foundations | Repo, `uv`, Postgres via Homebrew, Alembic, settings, `br` CLI (Typer), structured logs, cost ledger, `CLAUDE.md` | `br doctor` checks FFmpeg, FFprobe, Postgres and every API key. `make check` (ruff, mypy, pytest) is green. |
| M1 Brand and contracts | `brand_bible.yaml` (voice, look, LUT, pacing, banned claims). Pydantic models for every artifact. `edit_plan` v1 schema. | JSON Schemas are exported, and sample fixtures for every artifact validate. |
| M2 Provider layer | Adapters for OpenAI, Anthropic (critic), ElevenLabs (TTS, alignment, music, SFX) and Higgsfield (image, image-to-video), with async submit and poll, retries, idempotency cache, cost capture and a hard budget cap | Tests run offline against recorded fixtures. A live smoke test costs under $2. |
| M3 Thin vertical slice | Script, storyboard, narration, visuals, edit plan and FFmpeg render, with gates stubbed | `br run "What if Earth had rings" --minutes 1.5` outputs an MP4 and a cost report. |
| M4 Premiere spike and platform audits | Run the scorecard on 2 MCP servers. Submit the YouTube and TikTok API audits. | An ADR records the adapter decision, and both audit applications are submitted. |
| **Phase 2: Minimum viable pipeline** | | |
| M5 Orchestrator | Stage state machine, resumable `stage_runs`, retry budgets, escalation alerts | Killing a run mid-stage and running `br resume` finishes it, with every completed provider call served from cache. |
| M6 Research, script and fact-check gates | Cited dossier, critic rubric, independent claim verifier | On 3 roadmap topics every narrated claim has 2+ sources, and a deliberately planted false claim is caught. |
| M7 Visual QC and cost router | Vision scoring, regeneration loop, model routing per shot tier (hero, motion, still) | Seeded bad assets (watermark, warped hands, stray text) are rejected, and the cost per video is reported. |
| M8 Long-form assembly | 8–15 min, chapters, captions, music ducking, LUT. OTIO/XML export, plus the Premiere adapter if the spike passed. | A 10-minute render passes gate 11 and imports into Premiere cleanly. |
| M9 Review app | Local web UI (FastAPI + HTMX): watch, read the QC report, approve or reject with per-shot notes | A reject note on one shot regenerates only that shot and re-renders. |
| M10 Publish and shorts | YouTube upload (private, then scheduled), thumbnail, AI disclosure, 3–5 shorts | Video #1 is live, and the only human action was *Approve*. |
| M11 Analytics loop | YouTube Analytics pull, KPI views, cost per finished minute | Daily metrics land in the database, and the backlog re-ranks using performance. |
| **Phase 3: Optimization** | | |
| M12 Trend intelligence | Competitor channel tracking, idea generation and scoring | The weekly backlog refreshes without a human. |
| M13 Raise autonomy | Promote a stage's level when its gate pass rate holds for 10 videos | Manual interventions per video trend down across roadmap videos #1–12. |
| **Phase 4: Scaling** | | |
| M14 Throughput | Scheduler (launchd), 2–4 productions in parallel, provider concurrency limits | 3–4 documentaries a week within the monthly budget. |
| M15 Distribution | TikTok and Meta auto-posting once audits pass | Shorts publish to every platform after the one approval. |

## Claude Code working method

Claude Code builds everything. Your job is to describe each milestone well and judge the result against its criteria. The setup below makes both repeatable.

### Each milestone runs the same loop

1. **Describe.** Paste the milestone prompt (template below) and start in plan mode.
2. **Review the plan.** Claude proposes files, schemas and tests. You push back on scope before any code is written.
3. **Build.** Claude implements with tests. Hooks run formatting, types and fast tests after every edit.
4. **Independent review.** The `reviewer` subagent reads the diff in a fresh context against `CLAUDE.md` and the acceptance criteria.
5. **Accept.** You run the acceptance command yourself. Claude commits with a message that names the milestone, and appends an ADR for any decision it made.

### Files Claude Code reads every session

- `CLAUDE.md`: purpose, the 4D rules, architecture invariants, commands (`make check`, `br doctor`) and red lines. Red lines include: never call paid APIs in tests, never read or write secrets outside the Keychain helper, never publish without an approval row, and all provider calls go through `providers/`.
- `docs/ARCHITECTURE.md` (the architecture section of this plan) and `docs/adr/` (one file per decision).
- `.claude/agents/`:
    - `reviewer`: read-only code review against the criteria.
    - `provider-integrator`: reads a provider's docs and writes the adapter, fixtures and cost mapping.
    - `prompt-smith`: owns `prompts/` and the rubric prompts, and runs them against fixtures.
- `.claude/skills/`: `new-stage` and `new-provider` encode the pattern each one follows (schema, adapter, gate, tests, migration). The 10th stage is built the same way as the 1st.
- `.claude/settings.json` hooks: `ruff format` after edits, `pytest -m "not live"` on stop, and a pre-tool guard that blocks reads of `.env` and `git push --force`.

### Testing without burning money

- **Fake providers** for unit tests and offline runs (`br --offline`). They ship in the package (`brstudio/providers/fakes/`, ADR 0011), return the packaged contract samples, and make real media with FFmpeg.
- **Recorded cassettes** (`vcrpy`) for adapter tests, recorded once with live keys and replayed offline.
- **`@pytest.mark.live`** tests run only on request, with a per-run budget enforced by the cost ledger.
- **`--dry-run`** on every CLI command prints the planned provider calls and their estimated cost without making them.

### Milestone prompt template

```text
Milestone M3 — Thin vertical slice.
Context: read CLAUDE.md, docs/ARCHITECTURE.md, and the schemas in brstudio/contracts/.
Goal: `br run "<topic>" --minutes 1.5` produces an MP4 and a cost report.
In scope: stages 3, 6, 7, 8, 10, 11 with stub gates; FFmpegAdapter v0 (cuts, crossfade, narration + music).
Out of scope: research, QC, publishing, Premiere.
Constraints: all provider calls via providers/ with the cache; total live spend for this milestone ≤ $15.
Acceptance: (1) make check green, (2) the command above succeeds on two topics, (3) re-running costs $0 (cache hits).
Start in plan mode. List files you will create, the tests, and any decision that needs an ADR.
```

## Risks and decisions

The biggest business risk isn't technical. It's YouTube treating the channel as mass-produced AI content. That's why originality and research depth are gated in code, not left to taste.

| Risk | Mitigation built into the plan |
| --- | --- |
| Demonetization as "inauthentic" or repetitive AI content | Originality check against our own back catalogue (gate 12). Varied structures per pillar. Real research with citations in every description. Disclosure always on. |
| Factual errors in narration | `claims` table, two-model verification, contested claims cut automatically, sources published |
| Premiere automation is fragile or breaks on updates | FFmpeg path ships first. Premiere stays behind an adapter, runs on project copies, and the Premiere version is pinned. |
| Platform audits are slow or denied | Private uploads plus a one-click manual publish. Shorts uploaded by hand until TikTok and Meta approve. |
| Regeneration loops run up costs | Per-stage retry budgets, a per-production hard cap, a response cache and a cost router (cheap models for b-roll, premium for hero shots) |
| Visual inconsistency between shots | Style reference images per production, a brand LUT, a vision consistency score, and keyframe-first generation |
| Provider terms or model IDs change | Terms captured per asset in `licences`. Model registry kept in config. Provider adapters isolate the rest of the app. |
| Laptop limits (disk, render time) | `br doctor` checks free disk. Completed productions archive to external storage. Renders are queued, never run in parallel with generation polling. |

### Decisions (confirmed 29 Nov 2026)

| Decision | Choice | What changes in the plan |
| --- | --- | --- |
| Laptop OS | macOS | Homebrew installs FFmpeg and Postgres. Renders try VideoToolbox hardware encoding (`h264_videotoolbox`) and keep it if output passes gate 11. Scheduling uses launchd. API keys live in the macOS Keychain (`keyring`), and `.env` holds non-secrets only. The Premiere spike starts with prmcp, which has been tested on macOS Apple Silicon. |
| Budget | $20 hard cap of API spend per documentary | `productions.budget_usd` defaults to 20. See *Per-video budget* above. Subscriptions (ElevenLabs, Adobe) are tracked as monthly overhead, not per video. |
| Master format | 1080p at 24 fps (was 30, ADR 0028) | `edit_plan` defaults to 1920×1080 at 24 fps, the clip models' own rate, and shorts are 1080×1920 at 30 fps. Gate 8 rejects clips below 1080p. Media prep converts clips at other frame rates to 24 fps. |
| Narrator | ElevenLabs library voice | `voice_id` and voice settings are pinned in `brand_bible.yaml`, with a backup voice chosen. Check that voice's commercial-use terms before video #1. |
| Critic | Claude | GPT generates and Claude judges: every critic and fact-check call (gates 3, 4, 8, 12) goes to the Anthropic API through `providers/anthropic`. |
| Language | Python | As planned: Python 3.12 with `uv`. |
