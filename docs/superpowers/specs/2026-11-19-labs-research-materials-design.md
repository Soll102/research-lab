# Release 2: typed research materials and existing-results papers

Status: approved; OpenRouter free models only. Parent:
[Labs expansion](2026-11-19-labs-expansion-design.md).
Purpose: let researchers use real existing results without pretending a new
experiment ran. This release includes minimal usable import/approval controls.

## Boundary

Use optional `research_project.json` with `schema: 1`, project ID, question, mode,
venue profile, cutoff and material entries. Legacy workspace attachments still
work when it is absent. Add focused project, import, measurement and approval
modules under `python-app/core/`; wire through `Crew`, `CrewWorker`, checkpoints
and `WorkspacePanel` rather than creating a second native orchestrator.

Modes are `literature_synthesis`, `paper_from_existing_results`, `new_experiment`.
Material roles are `idea`, `experiment_log`, `measurements`, `figure`, `reference`.
IDs use lowercase kebab-case, 1–64 characters, unique within a project. Paths
are workspace-relative and validated by the existing jail before any read.

Explicitly add `.jsonl` to workspace text support. Accept UTF-8/UTF-8-BOM JSON,
JSONL, CSV, Markdown/text logs; reject malformed encodings/structured records
rather than interpreting replacement characters as checked numbers. Preserve
exact input bytes, roles, byte counts and SHA-256 snapshots.

Keep 8 attached material entries and 2 MiB per file. A registry may contain at
most 1,000 imported observations in this first release; larger inputs produce a
visible limit error, not silent sampling. Figures are explicit binary snapshots,
limited to PNG/JPEG/PDF and 2 MiB each; they are not executable text inputs.

## Structured observations

Canonical JSON/JSONL observations declare ID, experiment/run ID, method,
dataset/split, metric, value, unit, direction, conditions, trial status and
aggregation. CSV import uses an explicit saved column mapping to those fields;
it does not guess which numeric column is accuracy or latency.

Values are finite decimal strings validated with `decimal.Decimal`; JSON numeric
tokens are read without premature float rounding. Reject NaN/Infinity and
booleans. Negative results are valid observations; metric-specific range checks
apply only when explicitly declared. Unknown conditions/units remain null plus
issues, not invented defaults.
`value: null` is permitted for failed/excluded trials with an explicit reason;
it represents no measured value, not a numeric zero. A succeeded observation
requiring a value cannot use null or an undefined count ratio.

Conditions include optional hardware, software, model, precision, batch size,
context length and seed. Trial status is `succeeded | failed | excluded`, with
an explicit reason required for exclusion/failure. Aggregation is `raw | mean |
median | count_ratio`; supplied aggregate values do not create fictitious trials.
Duplicate observation IDs are invalid. Reused seeds/run IDs are flagged for
review rather than automatically called independent repetitions.

For `count_ratio`, require integer numerator/denominator with
`0 <= numerator <= denominator` and denominator > 0. Percentages must match
`100 * numerator / denominator` within 0.01 percentage points. Zero denominators
are undefined values with a recorded issue, never 0% or 100%.

Every observation binds its snapshot hash and exact JSON pointer/JSONL line/CSV
row-column location. Derived observations also bind calculation identity and
input observation IDs. Group/turn/setup-specific legacy receipts remain supported
through their current path; new domain-general observations do not use that
specialized schema as their universal key.

## Provenance, approval and privacy

Imported origin remains `user_reported`. Consistent arithmetic changes the
numeric validation status, not the collection origin. Only an actual executed
attempt is `locally_executed`; only a separate bound recalculation supplies an
`independently_recalculated` derivation. Original collection conditions stay
unverified unless independently established.

Validation records issue codes, material and observation IDs, severity, location,
input-integrity, parsing, arithmetic and condition status separately. Researcher
approval binds the project, inventory and registry hashes with name/time and
selected observation IDs. Approval does not suppress blocking corruption errors.
Hash changes invalidate approval and downstream writing/review, not sources
whose own bindings remain unchanged.

Approval of a successful observation subset includes a bound trial-context
record for its experiment/comparison groups: counts and IDs of the supplied
trials, success/failure/exclusion status, exclusion/failure reasons, selected
subset and declared scope. Failed/excluded trials in those groups cannot be
silently omitted. No numeric values from unapproved observations are promoted
to approved results. This record describes supplied snapshots only; it cannot
certify that the researcher supplied every experiment they ever ran.
If the necessary trial context is not approved/shared, block dependent empirical
rankings and results conclusions; literature-only or clearly limited drafts
remain available through their explicit modes.

Material selection asks consent before sending its contents to model providers.
Observation approval is distinct from provider-sharing consent. Offline parsing
does not send raw logs. A material marked local-only cannot be included in an LLM
prompt; approving its data is not implicit permission to share its derivations.

Sharing grants are explicit and independently scoped to `provider`,
`human_review` and `public_export`, each bound to specific artifact hashes and
its recipient/provider where applicable. Raw materials and derived observations,
tables, figures, trial summaries and manuscript passages are distinct artifacts.
Derived artifacts default to no sharing grant; a researcher may explicitly
share a derived artifact while keeping its raw input local-only. This exception
is recorded rather than inferred from observation approval.

Provider prompts use a consent-filtered projection across attachments, generated
context, summaries, source evidence and derived artifacts; checking raw files
alone is insufficient. A blocked ancestor must not leak through automatic
workspace/run-memory injection. Grant revocation cancels affected pending work,
prevents later requests/exports and invalidates dependent queued approvals;
already transmitted material cannot be recalled, and that limit is displayed.
Local immutable provenance remains retained. Every export/review packet and
provider request rechecks applicable grants immediately before publication/send.

Narrative logs are retained as attributable reported evidence, but cannot become
checked observations without an explicit researcher-confirmed structured entry.
LLM-assisted narrative extraction is deferred; no hidden parsing model request.

## Native pipeline integration

Keep `crew.results.ran` false for imports; add a separate `results_registry` and
quality envelope. Distinguish `has_approved_results` from `execution_succeeded`
where writer/design/analysis code currently relies on `ran`.

In existing-results mode, the manager plans a paper around supplied methodology
and results, not a new CPU experiment or a literature-only substitute. An
imported-results analysis node consumes approved observations without code
execution. Existing design/method review can critique supplied methodology but
cannot overwrite raw observations or grant retrospective execution approval.

The writer receives exact selected observations and provenance labels, with
deterministic table rendering. Published sources remain separately cited.
Missing measurements yield an evidence-gap draft or block dependent results
claims, never invented metrics. Results can support honest negative findings.

Checkpoints persist project mode and registry/inventory/approval hashes, never
credentials. Legacy checkpoints default to existing legacy mode behavior. New
mode checkpoints with missing/corrupt required registry state fail closed.

## Minimal user controls and acceptance

Extend the existing workspace file attachment controls with material role,
format/mapping, validation findings and explicit observation approval. Add a
project-mode selector independent of the existing experiment-permission checkbox.
Saved inputs cannot be edited in-place while a run uses them; start a new attempt
for changed project materials.

Offline acceptance covers exact CSV/JSONL locations, decimal preservation,
limits, traversal/links, duplicate IDs, failed/excluded trials, zero denominators,
wrong percentages, unknown units/hardware, narrative uncertainty, local-only
inputs/derived summaries, explicit derived-only sharing, distinct recipients,
revoked grants on pending requests/exports, adverse-trial context, null failed
trial values, consent/approval separation, modified snapshots, legacy resume, and an
existing-results paper with `run_experiments=False` and `ran=False` that retains
approved numbers. UI import/approval tests run without real model calls.
