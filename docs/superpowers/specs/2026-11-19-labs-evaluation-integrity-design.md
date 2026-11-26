# Release 1: trustworthy Labs evaluation

Status: approved; OpenRouter free models only. Parent:
[Labs expansion](2026-11-19-labs-expansion-design.md).
Purpose: make existing writing/discovery/pipeline evaluation reliable before
adding research-material or external-engine performance claims.

## Boundary and ownership

Keep `python-app/benchmarks/labs/benchmark.py` as the CLI. Add focused pure
helpers beside it for generation identity, scored-artifact validation and
comparison packets. Extend the existing read-only `audit.py`; do not merge its
integrity result into scientific quality. Production `Crew.ask()` stays the only
model call path for Labs benchmark runs.

Enforce the free-only policy in the lowest model transport as well as selectors:
exact validated `:free` IDs, fixed OpenRouter endpoint, zero-price provider caps
for prompt/completion/request/image, and no paid/direct-provider fallback.
Strict free discovery rejects absent/null/invalid pricing rather than treating it
as zero. Unknown capability or unavailable free models fail closed.

Frozen `data/cases.json` and `data/corpus.json` remain byte-identical. Existing
results remain readable and auditable. New runs use manifest schema 2; no
in-place migration marks a historical run as verified.

## Generation and scored-output contract

Record a generating harness hash, SHA-256 of `core/*.py`, Python version,
installed dependency name/version pairs, explicit model settings, dataset
hashes, track/variant, budgets and cutoff. This conservative identity may reject
an ablation after an irrelevant UI change; that is preferable to falsely
certifying identical code. Record the same identity on every case attempt.

The scorer has its own version/hash and history, separate from generation.
Changing the scorer can create a new assessment without retroactively changing
which code wrote the article. Writer and judge settings are separately named.

Provide the shared run-local production-token ledger and configurable finite
token cap here, so later engine studies do not depend on Release 5's UI/suite
for accounting. The proposed benchmark default is 100,000 total production
tokens, 80 requests, 90 seconds per model step and 15 minutes per project/variant.
Independent grading/calibration has separate accounting. Charge retries, reject
requests that cannot reserve bounded prompt/output capacity, retain actual usage,
and flag unknown/over-budget totals; ordinary app defaults remain unchanged.
Release 4 connects the same ledger to broker/native-proxy requests.

Every case result binds report and numbered registry hashes, attempt-relative
path, engine, generation identity, frozen execution receipt and request/token
usage. File paths must remain inside the run folder; reject links and traversal.
Do not use arbitrary absolute `attempt_dir` values to reload execution state.

New-result status is frozen in the scored row. Rescoring cannot upgrade a failed
pipeline because a top-level `run.json` is missing, nor because a later recovery
changed that file. Legacy rows lacking execution provenance remain unknown and
cannot count as verified pipeline completion.

## Resume and comparison

Preflight every reused manuscript, registry, frozen input and attempt receipt
before any write/model request. A changed generation identity blocks controlled
suite resume; use a new output folder. Ordinary app recovery is unchanged.
Preserve unfinished attempts. Unknown, duplicate or missing case rows do not
silently disappear from suite coverage.

Comparison profiles are `controlled_ablation`, `matched_engine_study` and
`descriptive`. `compare` defaults to `controlled_ablation` for schema-2
Labs/single-pass runs. It requires identical generation/environment identity, datasets, ordered
case selection, production settings and review protocol. Case-specific registry
hashes must match in the writing track; discovery/pipeline differences are
explicitly reported and the writing-strategy-only claim is not certified.

Provide an explicit descriptive comparison mode for legacy, cross-engine and
unmatched-source runs. It still checks immutable artifacts and reports every
mismatch; it never uses `controlled_ablation_verified: true`.
Reserve `matched_engine_study_verified` for the Release 4 engine-study contract;
it is not an alias for `controlled_ablation_verified`. A request for a verified
profile with unmatched required conditions fails rather than silently downgrading;
the user may explicitly create a descriptive comparison instead.

Reviewer packets contain `A.md`, `B.md`, `A.sources.json`, `B.sources.json`,
approved material context, the rubric and an unfilled decision form. Identity
mapping, original paths and engine/model labels are kept in `private/`.
Counterbalance order within paired topic families; blinding is imperfect when
prose/length reveals strategy, and that limitation is stated.
This source-text representation is for Markdown-native studies. Release 4
matched-engine packets use uniform PDF documents and a common extraction
protocol; they do not rename extracted external prose to an original `A.md`.
Packet/assessment manifests bind the chosen representation and extractor version.

## Diagnostics and grading

Invalid numeric citation IDs count as invalid identities in citation precision;
must-cite recall stays identity-based. Reference lists and code arrays do not
earn recall. Zero-source evidence-gap cases retain their separate diagnostic
semantics and are not rewarded as scientific-quality wins.

Require a recorded finding for each of the six existing rubric axes. Findings
declare `kind: source_claim | material_claim | editorial | evidence_gap`.
Supported `source_claim` findings require a matching source identity and literal
quote. `editorial` and `evidence_gap` findings may lack a paper source but cannot
claim verified scientific support. A `material_claim` requires an approved
material/measurement anchor once Release 2 is available; reject it before then.
Malformed/partial judge replies remain unjudged; no fallback perfect score.

Increment the rubric version when introducing that contract. Retain old
assessments and calibration artifacts; old calibration cannot certify the new
rubric. Add explicit controls for wrong-source attribution, fabricated local
numbers, suppressed limitations and unmatched-setting rankings. Semantic judge
decisions remain fallible even when their quotes bind correctly.

## Acceptance

Offline tests must cover: wrong-but-in-range source attribution as a judge
control; out-of-range grouped citations; changed registry on resume; changed
manuscript on compare; duplicate/missing rows; interrupted nested attempt;
absent/stale execution receipts; code/environment drift; null judges; malformed
axis findings; protected human decisions; and packet registry ordering.

Tests prove artifact and contract handling, not that a language model always
recognizes wrong attribution. Fresh live calibration/human review is opt-in.
Deliver updated CLI help/reproduction docs and a readable comparison warning
summary. A complete suite with unjudged drafts remains visibly unjudged.
