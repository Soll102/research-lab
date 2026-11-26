# Labs expansion with PaperOrchestra integration

Status: **approved on 19 November 2026**, with the user's overriding constraint:
**OpenRouter free models only**. Implementation still requires plan review and
an execution-method choice. No product code or dependencies are changed here.

## Intent

Extend the existing Python/PySide6 desktop app into a research workspace that
turns ideas and experimental logs into traceable conference-format drafts and
can evaluate both Labs and an optional PaperOrchestra writer. Preserve the
existing discovery, chat, literature-only, sandbox and export workflows.

The motivating evidence is the
[pipeline audit](../../2026-11-19-research-lab-audit.md): abstract-only writing
fixtures, unverified controlled comparisons, and no first-class imported-results
mode. The earlier
[ideas/logs proposal](2026-11-19-ideas-logs-to-paper.md) remains background;
this design supplies release boundaries and integration decisions.

## Approaches

- **Incremental Labs only:** lowest integration cost, but does not provide the
  external writer/baseline requested by the user.
- **Replace Labs with PaperOrchestra:** loses code-owned provenance, status and
  permission behavior; increases dependency and provider coupling. Rejected.
- **Incremental Labs plus optional PaperOrchestra:** selected by the user. Labs
  remains the default. External writing runs through a separately installed,
  pinned worker and common material/output contracts, with engine identity and
  comparison limitations retained.

Approved approach: use the existing OpenRouter free-model catalog for the adapted
integration; require container isolation for external writing; retain existing UI
styling; require explicit sharing grants for derived data; and ship the following
five independently testable subprojects in order. Direct upstream Gemini/OpenAI
mode is removed from scope by the free-only constraint.

## Releases and specs

| Release | Deliverable | Depends on | Detailed specification |
|---|---|---|---|
| 1 | Reliable benchmark comparison/resume/scoring | Existing app | [Evaluation integrity](2026-11-19-labs-evaluation-integrity-design.md) |
| 2 | Typed materials and existing-results papers, including import controls | Release 1 | [Research materials](2026-11-19-labs-research-materials-design.md) |
| 3 | Venue-aware native drafting and bound tables/figures | Release 2 | [Conference authoring](2026-11-19-labs-conference-authoring-design.md) |
| 4 | Optional isolated PaperOrchestra engines, minimum desktop controls and CLI comparison support | Releases 1–3 | [PaperOrchestra integration](2026-11-19-paper-orchestra-integration-design.md) |
| 5 | Research-quality UI and material-based evaluation suite | Releases 1–4 | [Quality workspace](2026-11-19-labs-quality-workspace-design.md) |

Each subproject gets its own implementation plan after this design is approved.
No release depends on a future release to make its primary feature usable.
Release 2 includes a minimal import/approval UI; Release 5 is the broader review
and evaluation workspace, not a prerequisite for creating existing-results papers.

## Global constraints

- Python 3.11 or newer; PySide6 desktop; Windows is the primary platform.
- Only OpenRouter `:free` models in the app's validated free catalog may be called, including every fallback and judge.
- No direct Gemini/OpenAI provider mode, paid model fallback or model-suffix rewriting.
- Keep Labs as the default engine and preserve existing report/survey workflows.
- Article prose is English; input notes may be in other languages.
- No automatic novelty certification, autonomous submission or acceptance probability.
- Imported logs must never be marked as locally executed merely to unlock Results sections.
- Every external/model execution requires explicit permission and finite budgets.
- Offline validation sends no model requests, installs no dependencies and executes no supplied code.
- Preserve frozen v1 benchmark inputs and all historical attempts and human decisions.
- Existing saved inputs remain subject to the 2 MiB per-file and 8-attachment limits.
- Human approvals are attributable records bound to exact artifacts; models cannot grant them.
- Never serialize credentials in project files, checkpoints, manifests, prompts or exported packages.
- Do not copy unreviewed upstream code into the desktop runtime or bundle its dependencies by default.
- Preserve Apache-2.0 notices when distributing adapted upstream code and record every adaptation.
- UI changes are additive, retain existing styling/components, and do not rebuild unrelated pages.

## Shared states and workflow

Project mode and writing engine are separate selections:

```text
mode: literature_synthesis | paper_from_existing_results | new_experiment
engine: labs | paper_orchestra_adapted
```

The external engines accept only `paper_from_existing_results` in their first
release. Other modes stay available through Labs. Engine switches start a fresh
attempt; they do not convert a checkpoint from one engine into another.

Keep existing `status`/`execution_status` compatibility fields. Add a versioned
quality envelope rather than changing every consumer of current run statuses:

```text
quality.material: not_applicable | valid | ambiguous | invalid
quality.measurement: not_applicable | reported | checked | unresolved
quality.manuscript: draft | needs_review | reviewed_draft
quality.venue: not_requested | compiled | failed | rules_unverified
quality.human: not_reviewed | changes_requested | approved_for_submission
```

`complete` means the selected engine's requested work finished; it never implies
that its scientific claims or venue rules passed. Preserve measured negative
results and unresolved issues. Missing values remain null, not zero.

The main workflow is freeze → validate/approve materials → discover sources →
plan contributions/sections → write → audit → bounded revision → export/review.
New execution rejoins through the same results registry without erasing origin.

## Evaluation strategy

Three independent dimensions are reported, never collapsed into a fabricated
publication-readiness score:

1. **Software and integrity:** regression tests, exact bindings, cancellation,
   immutable artifacts, resource and permission enforcement.
2. **Scientific fidelity:** numerical receipts, citation/source attribution,
   condition compatibility, exclusion handling and audit coverage.
3. **Editorial quality:** explicit model rubric, held-out controls and blinded
   human decisions, with coverage, disagreement and uncertainty shown.

The Labs/single-pass controlled ablation uses identical generation code,
materials, model/settings and review protocol. Cross-engine comparisons record
whether sources and provider/model conditions were actually matched. Adapted
PaperOrchestra runs with unmatched sources/models are descriptive comparisons,
not controlled ablations. No claim of outperforming PaperOrchestra is inferred
from our public development fixtures or its unreleased dataset.

Comparison profiles are `controlled_ablation`, `matched_engine_study` and
`descriptive`, with separate verification flags. Cross-engine matched review uses
the same PDF/extraction protocol for both drafts. The initial resource condition
is a common 100,000-production-token cap per project/variant, 80 requests,
90-second model-step deadline and 15-minute production deadline; actual
consumption and independent-evaluation usage remain separately reported.
These caps are proposed benchmark defaults, not changes to ordinary app budgets.
Only actual production token totals within 5% of each other qualify for the
additional `actual_token_matched` flag. Equal caps alone do not establish equal
cost, effort or consumption. Monetary cost is null where unreported.

Live benchmarks are a separate, explicitly authorized operation. Implementation
and CI use fake transports/fixtures. Release acceptance is based on the tests
in each subproject; obtaining human quality data is not silently assumed.

## Non-goals and anti-goals

No full desktop rewrite, cloud multi-user service, experiment-tracker migration,
unbounded autonomous research, synthetic testimonials/quality wins, import-time
execution, automatic upstream updates, or forced paid provider setup. It is a
failure if a polished PDF hides missing evidence, if a retry reuses stale numbers,
or if external writing sends unrelated workspace files or evaluator gold.

## Approval and implementation

Design/planning checklist:

- [x] Inspect current pipeline, benchmark evidence and pinned upstream behavior.
- [x] Present approaches and record the user's combined selection.
- [x] Write the parent design and independently testable release specifications.
- [x] Complete the fresh builder check and resolve material ambiguities.
- [x] Obtain the user's approval of the detailed design and builder proposals, constrained to OpenRouter free models only.
- [x] Write one implementation plan per release, with tests and exact interfaces.
- [x] Self-review the plans for coverage, step size and interface consistency.
- [ ] Obtain plan review and an execution-method choice before product changes.

Approval covers the functional scope and the explicitly marked builder
proposals. Implementation remains gated on separate task-by-task plans and the
user's execution-method choice. Existing uncommitted app changes must not be
reverted or included in an implementation commit merely because a planned file
also contains them.

Builder-check resolutions: sharing inheritance/revocation is defined in Release
2; external numeric-table policy and canonical formats in Releases 3/4; separate
comparison profiles in Releases 1/4; resource-matching policy in Release 5;
failed-trial context in Release 2; minimum external-engine desktop access in
Release 4. The user approved the design with free-only routing; direct upstream
provider/reference execution is therefore excluded.

## Implementation plans for review

1. [Evaluation integrity](../plans/2026-11-19-labs-evaluation-integrity.md)
2. [Research materials](../plans/2026-11-19-labs-research-materials.md)
3. [Conference authoring](../plans/2026-11-19-labs-conference-authoring.md)
4. [Free-only PaperOrchestra integration](../plans/2026-11-19-paper-orchestra-integration.md)
5. [Quality workspace and material benchmark](../plans/2026-11-19-labs-quality-workspace.md)

Each contains six independently testable tasks with red/green verification,
exact file/API boundaries and scoped implementation commits. Writing these
plans does not execute their tests, installation steps, commits or live runs.
