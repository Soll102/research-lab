# Research lab framework: ideas + experimental logs → conference draft

Status: **proposed**, following the
[benchmark/pipeline audit](../../2026-11-19-research-lab-audit.md).
This specification does not claim the features below are implemented.

## Product boundary

Make Labs a persistent research project workspace, not merely a longer-report
generator. A researcher supplies ideas and existing experimental material; Labs
helps organize evidence, identify what is missing, build an argument, draft and
revise a conference-format manuscript, and export a reproducible review package.

Three distinct modes:

1. **Literature synthesis:** sources and notes, no claimed local measurements.
2. **Paper from existing results:** ingest user logs/tables; label their provenance
   and optionally recalculate them. No experiment execution is needed to draft.
3. **New experiment:** review a protocol and execute only with current sandbox
   permission. Its output enters the same results registry as imported material,
   but retains a distinct origin.

`run_experiments=False` must not mean "ignore existing experimental evidence."
Imported logs must never be marked as locally executed merely to unlock Results
sections. Existing report/survey flows and old runs remain supported.

## Workflow and human ownership

```text
Idea + logs + tables + figures + venue profile
                  ↓
Freeze materials → inventory and integrity checks
                  ↓
Typed result extraction → numerical/condition validation → researcher approval
                  ↓
Provisional story → literature discovery → citation/evidence map
                  ↓
Final contribution and section contracts
                  ↓
Source-grounded writing + deterministic tables/plots → abstract last
                  ↓
Claim audit + method critique + venue/layout checks
                  ↓
Bounded targeted revisions ↔ researcher review
                  ↓
Conference-format draft + bibliography + figures + provenance + unresolved issues
```

New-experiment mode branches after approved protocol design and rejoins at the
results registry. Data extraction is interpretation until checked: researchers
confirm ambiguous mappings, units, duplicate trials and intended contributions.
They also own novelty assessment, authorship, ethics and final submission.

## Project contract

Use a versioned `research_project.json`, initially optional for existing Labs
workspaces. Paths are workspace-relative; imports are explicit, hashed snapshots,
not permission to recursively read a folder. No credentials or arbitrary attached
instructions become executable configuration.

Illustrative structure, not a finalized parser schema:

```json
{
  "schema": 1,
  "project_id": "attention-memory-study",
  "mode": "paper_from_existing_results",
  "question": "Under matched conditions, which memory tradeoffs are observed?",
  "venue": {"profile": "cvpr-2027-review", "submission_id": null},
  "materials": [
    {"id": "idea-1", "role": "idea", "path": "notes/idea.md"},
    {"id": "log-1", "role": "experiment_log", "path": "data/trial-log.jsonl"},
    {"id": "table-1", "role": "measurements", "path": "data/results.csv"}
  ],
  "execution": {"enabled": false},
  "research_cutoff": "2026-10-31"
}
```

Validate role and path allowlists, schema version, unique IDs, byte/record limits,
and declared data formats before model calls. Support JSON/JSONL and CSV first,
plus narrative Markdown/text logs with explicit ambiguity records. A malformed
log is not silently converted into valid measurements. Add JSONL support to the
current workspace text policy deliberately; it is not currently in `TEXT_EXT`.

Snapshot manifests record each material's role, SHA-256, byte count and consent
to send selected contents to the model provider. Larger raw datasets remain
local artifacts, with derived validated facts selected for model context. A
missing preview must not imply the complete experiment log was consumed.

## Results and scientific evidence contracts

Each numeric observation needs:

| Field group | Required information |
|---|---|
| Identity | Measurement ID, experiment/run ID, method, dataset and split |
| Conditions | Hardware/software, model/configuration, precision, batch/context size, seed where applicable |
| Value | Metric name, value, unit, direction, denominator and aggregation policy |
| Origin | `user_reported`, `locally_executed`, or `independently_recalculated` |
| Binding | Raw file hash + row/span/JSON pointer; calculation/code version and input hashes for derived values |
| Validity | Passed checks, unresolved conditions, failed/excluded trials and exclusion reasons |
| Uncertainty | Actual repetitions and justified intervals; absence is explicit |

Provenance is multi-dimensional: byte integrity, parsing validity, numerical
recalculation and original collection conditions are separate states. A checksum
does not verify the experiment. A recomputed metric does not establish that the
original data collection was unbiased or that the claimed hardware was used.

Maintain a separate contribution/claim registry:

- **Published finding:** exact source text and citation identity.
- **Observed local result:** validated measurement IDs and conditions.
- **User-reported result:** attributable raw material, not presented as independently verified.
- **Interpretation:** explicit derivation/argument and supporting evidence IDs.
- **Hypothesis/proposed experiment:** no measured-result language.

Contradictory and negative results remain visible. Missing evidence creates an
issue or a narrower conclusion, not an invented measurement or a padded section.
Unknown units/conditions must block comparative rankings that depend on them.

## Tables and figures

Generate numerical tables deterministically from the validated registry, not from
LLM-retyped values. Generalize the existing `crew_results.py` packet/rendering
pattern without imposing its group/turn/setup-specific receipt format on every
research domain. Keep legacy verification receipts readable.

Each plot records measurement IDs, transformations, axis units, filtering,
uncertainty policy, generating script/configuration, and data/output hashes.
Plot generation uses the existing sandbox policy; supplying an experiment log
does not grant execution permission. Without permission, include safe existing
figures with stated provenance or defer plot generation.

Conceptual diagrams are labeled as illustrations rather than measurements.
Imported figures without accessible data can be included but cannot pass a
data-lineage check. The reviewer checks captions against the represented values
and conditions, not merely whether an image file exists.

## Venue-aware manuscript contract

Load an explicit pinned venue profile **before planning**, including style
identity, anonymous/review mode, section guidance, page policy, reference policy,
required statements and supplementary-material rules. Unknown/upcoming rules
remain unverified rather than guessed from the venue name.

The contribution map connects each proposed contribution to actual evidence and
limitations. Literature discovery supports that story without manufacturing
novelty. A provisional outline can guide search, but the final section contracts
must follow checked results and discovered related work.

Section contracts bind accepted claim IDs, measurement IDs, citation keys,
figure/table IDs, and a venue-aware space budget. Draft the abstract after the
body. Results sections may report imported evidence honestly even when new
execution is disabled. Internal verification narration stays in the review
package unless it is relevant methodology, not repetitive manuscript boilerplate.

The compile loop checks TeX errors, unresolved citations, missing assets,
overfull boxes and applicable page limits. A successful PDF build is a layout
check, not scientific acceptance. Revisions target flagged sections and preserve
the prior bound manuscript/review when a candidate regresses.

## State, persistence and outputs

Track independent statuses, not one success Boolean:

```text
execution_status: complete | interrupted | failed | not_requested
material_status: valid | ambiguous | invalid
measurement_status: reported | checked | unresolved
manuscript_status: draft | needs_review | reviewed_draft
venue_status: compiled | failed | rules_unverified
human_status: not_reviewed | changes_requested | approved_for_submission
```

Human approval is a dated, attributable record bound to the exact draft/package;
automated roles cannot write it. Changing material hashes invalidates dependent
results/plans/drafts/reviews, not unrelated discovery artifacts. Changed code or
provider configuration creates a new generation segment with per-node/per-case
bindings. Execution permission is always rechecked on resume.

Suggested optional layout within the existing workspace:

```text
research_project.json
notes/                         ideas and researcher decisions
data/                          user logs and measurement inputs
experiments/                   isolated execution attempts, when authorized
runs/<id>/
  inputs/                      immutable material snapshots
  materials_inventory.json
  results_registry.json
  result_validation.json
  contribution_map.json
  evidence_ledger.json         existing source-linked contract
  08a_manuscript_plan.json     extend existing story/section contracts
  figures/                     plots plus provenance sidecars
  08_report.md
  readiness.json              extend, preserving old fields
  context/checkpoint.json
exports/<id>/                  venue project, PDF, provenance and review issues
```

Reports remain available as one output; the manuscript and review package become
first-class outputs. Do not export unrelated workspace files, raw secrets, or
hidden evaluator gold in a manuscript ZIP.

## Implementation sequence

1. **Evaluation integrity:** pin harness/dependencies/per-case code; repair
   resume/source checks, immutable comparison packets and pipeline rescoring.
2. **Materials MVP:** optional project schema, explicit role selection/import UI,
   frozen inventory and paper-from-existing-results mode. Reuse workspace jailing,
   checkpoints, source discovery and manuscript planning.
3. **Results MVP:** deterministic JSON/CSV adapters, generic measurement registry,
   checks and researcher approval. Connect checked results to existing writer
   packets without assigning `ran=True` to imports.
4. **Conference draft MVP:** contribution/section bindings, venue profile before
   writing, reproducible tables/plot lineage and bounded compile/review loop.
5. **Research validation:** held-out project fixtures, independent domain review,
   repeated matched runs and cost/reliability reporting.

Prefer small modules around the current DAG rather than a separate orchestration
framework or unreviewed upstream dependency. Any upstream code reuse requires
license preservation and an independent review of filesystem/execution behavior.

## Benchmark extension and acceptance criteria

Keep LabsPaperBench v1 as a stable writing fixture. Define a versioned separate
suite with these tracks:

| Track | Frozen inputs | Primary checks |
|---|---|---|
| Material ingestion | Ideas + heterogeneous logs/tables | Extraction accuracy, units, completeness, ambiguity and provenance |
| Results validation | Known valid and corrupted measurements | Denominators, arithmetic, duplicate/failed trials, uncertainty and condition mismatch |
| Log-to-manuscript | Approved results + literature + venue | Number/caption consistency, claim attribution, contribution fidelity and human quality |
| Recovery | Same projects with interruptions/material changes | No stale values, exact bindings, honest status and permission enforcement |
| Conference export | Bound draft + assets + venue profile | Compile/assets/citation/page/anonymity checks; no scientific-quality inference |
| Live discovery | Separately specified questions/cutoffs | Provider coverage/outages and full-text retrieval, apart from writing quality |

Include negative/null results, contradictions between notes and logs, missing
hardware, mixed units, swapped labels, wrong denominators, duplicate seeds,
failed runs, stale/missing figures and full-text-only limitations. Gold numeric
receipts and expected judgments stay outside production input directories and
all writer/judge context. Prefer unpublished/synthetic controlled materials plus
expert-curated full-text tasks to reduce reliance on familiar abstracts.

Before claiming readiness of the new workflow:

- Every manuscript number/table cell has a checked measurement or published-source
  binding; missing bindings are visible blockers, not silently ignored.
- Every required numeric corruption fixture is detected, and valid negative/null
  fixtures remain publishable as honest drafts rather than false success claims.
- Every plot and caption is bound to data or clearly labeled as an unverified
  supplied illustration.
- Resume/invalidation fixtures cannot reuse stale results or human approvals.
- Venue fixtures compile with resolved citations/assets and verified applicable
  formatting rules; absent venue rules remain explicitly unverified.
- Existing literature-only and execution-permission regressions still pass.
- Human review is collected before asserting quality gains; report missing
  judgments, disagreement and failure coverage rather than imputing wins.

Pre-register quality dimensions, acceptable false-positive/false-negative rates,
budget limits and the decision rule before held-out evaluation. Use the same
generation code/model/settings and raw inputs for the single-pass ablation;
add a cost-matched condition to distinguish orchestration gains from extra tokens.
Repeat stochastic runs, counterbalance review order, and analyze sparse/dense
variants at the shared-project/topic level. Estimate quality uncertainty with
enough independent projects; do not treat correlated variants as extra domains.

PaperOrchestra can be a separately implemented external baseline only after
matching materials, model access, venue and resources. Its unavailable public
dataset prevents claiming benchmark equivalence from the README alone.

## Explicit non-goals

No automatic novelty certification, fabricated experiments, autonomous conference
submission, inferred author consent, unsandboxed execution, or acceptance
probability. The product promise is a **traceable conference-format draft with
reviewable evidence and unresolved scientific questions**.
