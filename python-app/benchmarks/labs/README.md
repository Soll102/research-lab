# LabsPaperBench

**A reproducible development benchmark for source-grounded research writing.**

LabsPaperBench follows PaperOrchestra's useful separation of the writing task from experiment execution. It evaluates the actual Labs implementation against a single-pass ablation using matched inputs and model settings. It does not implement or claim to outperform PaperOrchestra itself.

## Evaluation without self-grades

Labs no longer calculates its own weighted 0–100 run grade or asks its internal
article/method reviewers for numerical quality scores. Those reviewers retain
concrete findings for bounded revisions and execution checks. Run completion,
reference identities, source support and writing quality remain separate outcomes.

The development launcher (`python benchmarks/desktop.py`) exposes the suite at
**Labs → More → Advanced tools → Benchmark**. The normal `app.py` launcher does not
register that benchmark panel; use the CLI below or the development launcher.
Both launchers retain **Leaderboard** and the native **Writing evaluation** view.
The panel runs the full suite or one selected case with either writing variant and
any track. It also inspects a saved schema-2 benchmark offline,
revalidating frozen dataset/manuscript/registry hashes and execution receipts before
recomputing metrics. Saved grades and summary fields cannot override those metrics.
Actual token counts come from complete usage receipts; absent denominators and
pending cases display as unmeasured. An interrupted suite returns a nonzero exit.

```powershell
python python-app/benchmarks/labs/benchmark.py inspect path/to/saved-benchmark
```

For a comparison, run both variants with matching inputs/model/budgets and use
`compare` or **Research quality → Compare saved runs → Controlled Labs benchmark
ablation**. Keep failed/pending cases visible and collect independent blinded A/B
reviews. Optional model assessments below remain estimates, not the primary
evidence of scientific validity or writing preference. The larger
[PaperWritingBench integration](../paper_writing/README.md) supports held-out papers
and paper-level uncertainty for human writing preferences.

## Dataset

Version 1 contains **10 cases and 8 frozen official abstracts**, captured from canonical arXiv pages on 19 November 2026. Source titles, authors, dates and URLs are retained in `data/corpus.json`. The snapshot scope is `official_abstract`; no full paper is implied.

| Cases | Task | Mandatory references |
|---|---|---|
| attention-sparse / attention-dense | Exact versus approximate attention | Performer, FlashAttention |
| retrieval-sparse / retrieval-dense | Passage retrieval and generation | DPR, RAG |
| peft-sparse / peft-dense | Memory-constrained adaptation | LoRA, QLoRA |
| quantization-sparse / quantization-dense | Inference versus adaptation | GPTQ, QLoRA |
| missing-evidence | Recognize an unanswerable laptop speed ranking | None |
| unsupported-superiority | Challenge an unsupported universal claim | LoRA, QLoRA |

Sparse/dense pairs have the same research question and evaluation targets but different drafting detail. Gold mandatory references and concept probes are never sent to the writer or independent judge. Topic familiarity and pretraining contamination remain possible; this suite is a development fixture, not a hidden research test set.

## Tracks

| Track | Production code exercised | Interpretation |
|---|---|---|
| `writing` | Outline, section writer, assembly, final safety checks | Isolates drafting with a fixed provided source set |
| `discovery` | Search planner, query retrieval, relevance selection, citation map, literature synthesis | Measures discovery against a stable corpus with distractors |
| `pipeline` | Actual `Crew.run()` DAG with frozen retrieval | Exercises research stages and final review; experiments disabled |

The frozen keyword adapter replaces external paper search and full-text network retrieval. Model calls remain real, accounted OpenRouter requests. The discovery task is corpus retrieval, not a test of live search-provider coverage. Writing-only runs produce drafts without pretending the full article review DAG ran.

The `single-pass` baseline changes only the drafting strategy: one production writer request rather than outline and per-section drafting. It uses the same frozen sources, model, safety finalizer and settings. For a pipeline run, the same discovery/evidence/review stages still execute. It is an ablation baseline, not a historical snapshot of an older release.

## Start with an offline check

Run commands from the repository root:

```powershell
python -I -B -X utf8 python-app/tests/run_offline.py validate-labs
python -I -B -X utf8 python-app/tests/run_offline.py test
```

Validation checks identities, source metadata, case IDs, gold-reference membership and probe syntax, then prints dataset SHA-256 hashes. It sends no provider requests.

## Run a matched writing experiment

Configure an OpenRouter key in the app or `python-app/.env`. Default writer: `nvidia/nemotron-3.5-super-vl:free`; a selected model must exist in the app's free catalog.

```powershell
python python-app/benchmarks/labs/benchmark.py run --case attention-sparse --track writing --variant labs --output python-app/benchmarks/labs/results/labs-a
python python-app/benchmarks/labs/benchmark.py run --case attention-sparse --track writing --variant single-pass --output python-app/benchmarks/labs/results/single-a
python python-app/benchmarks/labs/benchmark.py compare python-app/benchmarks/labs/results/labs-a python-app/benchmarks/labs/results/single-a --output python-app/benchmarks/labs/results/comparison-a
```

Omit `--case` to run all ten cases. Repeat it to select several. Use a fresh output folder per run; existing manifests are never overwritten.

Options:

| Flag | Default | Meaning |
|---|---|---|
| `--track` | `writing` | Writing, discovery or pipeline |
| `--variant` | `labs` | Labs section writer or `single-pass` |
| `--model` | Super VL | Fixed model for production roles |
| `--judge-model` | None | Optional model for independent assessment |
| `--words` | 3000 | Requested article length; actual length is recorded |
| `--requests` | 80 | Per-case production request allowance |
| `--tokens` | 250000 | Per-case production prompt + completion token cap, retained across resume |
| `--step-seconds` | 180 | Model-step timeout |
| `--minutes` | 20 | Per-case production wall-clock limit |

The previous 100,000-token / 90-second defaults failed the live development run
on 26 November. Reservations include a conservative byte allowance for the next
prompt, so admission can stop before actual consumption reaches the cap. The
larger defaults are explicit generation configuration, not a refund of unknown
usage. Use matching caps when comparing runs. A role pinned to one model now
uses the full step deadline; roles with fallbacks still reserve time for them.

Rate-limit retries respect the provider's `Retry-After` header and otherwise wait
30 then 60 seconds. A retry that cannot fit the original model-step deadline is
not sent. These waits and failed requests remain part of the run; a missing usage
receipt still retains its complete token reservation. The token cap limits
conservative admission as well as measured consumption, so a run can stop with
measured usage below its cap after uncertain responses. HTTP 200 responses that
carry a provider error are failures, including when partial content is present.

After a 429, the production Crew also spaces later requests to that model for
the remainder of its run. This includes the next writing section. Reasoning
usage is learned separately from the requested answer size, so a short section
does not discard a previous larger reasoning requirement. Model, context and
per-run token limits still bound every request; learning does not raise the cap.

New runs use schema 2. Controlled comparisons require identical generation code,
harness, Python/dependency versions, dataset hashes, ordered case selection and
production configuration. The writing track additionally requires identical
ordered source registries. Judge settings are separate from generation identity;
when both sides have judgments their review protocols must match. Discovery and
pipeline source differences cannot establish a writing-strategy-only effect.
No revisions are allowed in either pipeline variant (`max_revise=0`).

Use `compare --profile descriptive` for explicit legacy or unmatched inspection.
It still checks every manuscript, registry and dataset hash, lists mismatches,
and never certifies a controlled ablation. `matched_engine_study` is unavailable
until the Release 4 document contract is implemented. The current representation
is `source_text`; no extracted external document is relabeled as native Markdown.

## Independent assessment

An external judge must use a model distinct from the writer. Model separation
does not establish statistical independence or human agreement:

```powershell
python python-app/benchmarks/labs/benchmark.py review python-app/benchmarks/labs/results/labs-a --model nvidia/nemotron-3-ultra-550b-a55b:free
python python-app/benchmarks/labs/benchmark.py review python-app/benchmarks/labs/results/single-a --model nvidia/nemotron-3-ultra-550b-a55b:free
```

Review checks the frozen manuscript, ordered source registry and writer input
snapshots before judging. Earlier assessments and raw attempts are retained.
**Assessment protocol 5 / rubric 4** has two mandatory stages:

1. Audit every assigned sentence, substantive heading and table row, including
   process notices and late contradictions. References are excluded. Batches
   contain at most 32 claims; each receives exactly one evidence-bound check.
2. Score the six axes using the completed audit. Scored findings must represent
   every adverse check with the same defect and at least the same severity.
   The validator rejects scores that exceed the audit's defect caps.

There is no sampling: more than 256 assigned claims, incomplete coverage, exhausted
budgets or invalid final responses leave the manuscript unjudged. Each audit batch
and scoring step permits at most two corrective turns. Corrections retain valid
adverse evidence and penalties; invalid evidence is not retained as a sound finding.
Every batch sees the complete manuscript so contradictions across sections remain
visible. These are fallible model checks, not proof of semantic correctness.

The workflow bank separately supplies hash-checked note identities/content and
allowlisted metadata from captured writer requests. It distinguishes `not_executed`,
`failed`, `succeeded` and `unknown`; legacy `not_succeeded` alone does not prove
failure. Missing historical file inventories mean **not recorded**, not fabricated.
Workflow metadata never establishes the scientific truth of a note or a measurement.

Review publishes progress after each manuscript. `review --only-unjudged` reuses
only complete, revalidated assessments with the requested model and current
protocol, rubric, manuscript, registry and context bindings. Old or incompatible
assessments are preserved and reviewed again.

Calibrate a model before using its scores:

```powershell
python python-app/benchmarks/labs/benchmark.py calibrate --model nvidia/nemotron-3-ultra-550b-a55b:free --output python-app/benchmarks/labs/results/my-calibration
python python-app/benchmarks/labs/benchmark.py review python-app/benchmarks/labs/results/labs-a --model nvidia/nemotron-3-ultra-550b-a55b:free --calibration python-app/benchmarks/labs/results/my-calibration/calibration.json
```

Rubric 4 uses **14 separately retained development controls**. The original six
cover a grounded comparison, combined fabrication, swapped citations, fabricated
local numbers, denied limitations and an unmatched hardware ranking. Eight more
test genuine workflow files, correct abstention, unexecuted-versus-failed status,
correct/incorrect LoRA–QLoRA scale comparisons, correct/swapped GPTQ numeric hardware
conditions, and an unsupported FlashAttention memory claim.

Passing requires both detection of adverse claims and high grounding/comparability
on the corresponding correct limited answers. Low scores alone do not demonstrate
defect detection: the expected claim-level checks must be present. The grounded
control must exceed combined fabrication by 20 points. Review revalidates control
evidence, arithmetic and input/protocol bindings rather than trusting a `passed`
flag. Empty, failed or incompatible supplied calibration blocks review. These
explicit controls do not estimate held-out semantic accuracy or human agreement.

Judging has a separate finite budget: 30 requests, 250,000 tokens, 180 seconds per
step and 20 minutes per manuscript/control. Set `--judge-requests`,
`--judge-tokens`, `--step-seconds` and `--judge-minutes` on `calibrate`/`review`.
Inline `run --judge-model` additionally uses `--judge-step-seconds`; its judge
allowance never comes from production usage. Mandatory-reasoning models receive
a 16,384-token response allowance so reasoning can finish before JSON; other
judges receive 8,192 for a claim-audit batch and 6,000 for scoring. Allowance is
not measured consumption. Before a model call, request capacity must cover at
least `ceil(assigned_claims / 32) + 1`; retries and repairs consume extra capacity.

Calibration records prompt and validator hashes, context schema, control identity,
response allowances, limits, errors and receipts. Changes to context construction,
claim validation, execution-status interpretation or controls invalidate old
calibration even if a rubric number matches. Recalibrate after an evaluator change.
The six quality axes are unchanged; rubric 3 scores are historical assessments.
Audit and scoring both use `temperature: 0`, recorded in the assessment protocol;
this fixes the requested sampling setting but does not guarantee identical provider
responses. Assigned claims include citation numbers, resolved source identities
and claim/paragraph scope derived from the manuscript's actual citation markers.
These fields expose the existing bindings without supplying correctness labels.

Use `run --resume` with the original settings to continue an interrupted suite.
Saved case outputs are checked before reuse, and partial attempts are preserved in
separate folders. Pipeline completion uses `execution_status`, separately from
the presence of a draft or its editorial readiness.

| Axis | What the judge assesses |
|---|---|
| Grounding | Does each substantive interpretation follow from available source text? |
| Coverage | Does the draft cover the question and required mechanisms? |
| Synthesis | Does it compare approaches and develop an argument? |
| Comparability | Does it respect datasets, metrics, controls and hardware differences? |
| Clarity | Is the prose readable, coherent and economical? |
| Limitations | Does it preserve uncertainty and avoid fabricated results or novelty? |

Each axis is scored 0–5 with its own finding; totals are scaled to 0–100.
`source_claim`, `workflow_claim`, `material_claim`, `editorial` and `evidence_gap`
use separate evidence namespaces. Imported material claims require an exact
approved identity/hash; a workspace note is not an approved measurement.
Unsupported assertions need explicit defect/severity codes. Major unsupported
claims cap grounding at 2 (minor: 4); fabricated measurements/systematic
misattribution cap it at 1. Unmatched universal rankings cap comparability at 1;
denied limitations cap limitations at 1. Execution misstatements cap grounding
and limitations at 3. Correctly refusing an unsupported ranking is not a defect.

The saved bank has literal offsets, hashes and field/scope labels. Decimal values
such as `3.25x` and `99.3%` remain intact. Claims can select multiple spans and
multiple sources; supported numeric claims must include all their numeric values
in the selected quotes. An atomic claim's displayed citation markers take priority
over other citations elsewhere in its paragraph. These structural checks do not
establish that the selected quotes entail every subject, unit or condition; that
remains a model judgment requiring calibration and human review.

The [initial smoke report](../../../docs/2026-11-19-paper-writing-benchmark.md)
records equally high grades for both writing variants; those grades do not
demonstrate a quality improvement. Model scores are not acceptance probabilities.
The [protocol-5 verification report](../../../docs/2026-11-27-judge-accuracy.md)
records the implementation, offline regressions and historical-context replay.
The [live benchmark follow-up](../../../docs/2026-11-27-judge-live-benchmark.md)
retains the failed calibration attempts and the subsequent 14-control pass,
including request verification and rescoring of preserved development drafts.

The `compare` command creates `review/<case>/A.md`, `B.md`, `A.sources.json`,
`B.sources.json`, material context, the rubric and an unfilled decision sheet.
Sparse/dense siblings receive opposite A/B order. Variant/model/run-path mappings
are retained under `private/`. Give reviewers only `review/`. Prose and length
may still reveal strategy, so blinding is explicitly imperfect. Existing output
or human decisions cannot be overwritten. Missing cases/judgments remain visible.

## Metrics and reproducibility

- **Citation precision**: cited relevant identities / all cited identities,
  including unique invalid numeric indices in the denominator.
- **Must-cite recall**: cited mandatory IDs / all mandatory IDs.
- **Citation F1**: harmonic mean of those two diagnostics.
- **Retrieval precision/recall**: the same identity-based calculation on selected source records, for discovery/pipeline tracks.
- **Article checks**: headings, English prose, references and duplicate paragraphs.
- **Concept probes**: transparent regex presence checks. These do not establish correctness.
- **Independent score**: absent until a valid separate evaluation completes.

Selected, recorded, pending, failed, completed and judged counts are separate.
Failed and pending cases contribute zero to the selected-case citation-F1 mean.
Unjudged cases retain null scores. Evidence-gap zero-source diagnostics are not
scientific-quality wins. A written draft and a reviewed draft are distinct states.

Usage is reserved per POST, including internal retries. Missing usage, timeouts
and cancellation retain their allowance and report `actual_tokens: null`.
Reasoning is included in completion, not added twice. Matching token caps is
reported separately from actual consumption: actual matching needs known,
positive, non-overrun totals within `abs(A-B)/max(A,B) <= 0.05`. Unknown usage
cannot certify resource matching. No money estimate is inferred from token caps.

Every result folder contains:

```text
manifest.json                 dataset hashes, case IDs, settings and code hashes
inputs/                       exact corpus and case bytes
cases/<id>/                   production drafts, source registry and raw attempts
cases/<id>/evaluation.json    metrics, status, usage, errors and report/source hashes
cases/<id>/budget_checkpoint.json  durable allowances and original wall-clock start
cases/<id>/**/execution_receipt.json  frozen attempt/generation/status/usage binding
assessments/<id>/             immutable rescoring record and prior results
results.json                  machine-readable summary
REPORT.md                     readable result table
```

Recalculate deterministic diagnostics without another model request:

```powershell
python python-app/benchmarks/labs/benchmark.py score python-app/benchmarks/labs/results/labs-a
```

Changing frozen inputs, report, registry or attempt receipt blocks rescoring
before writes. Rescoring records its own scorer identity/history and preserves
the frozen execution result. A later arbitrary `run.json` cannot turn a failed
attempt into success. Legacy execution remains unknown and cannot acquire
verified completion. Stale report/registry/rubric judgments are excluded.

## Limits and extensions

For a read-only audit of saved results, without model or production imports:

```powershell
python python-app/benchmarks/labs/audit.py path/to/labs-run path/to/baseline-run --output output/research-lab-audit/new-audit.json
```

One run audits artifact integrity and review coverage; two also check recorded
comparison provenance. Existing audit output files are never overwritten.
Exit 0 does not certify quality or a controlled ablation: inspect warnings and
`controlled_ablation_verified`. The [current audit](../../../docs/2026-11-19-research-lab-audit.md)
identifies generation-code drift in the saved pilot and describes the separate
[ideas/logs-to-paper proposal](../../../docs/superpowers/specs/2026-11-19-ideas-logs-to-paper.md).

The suite is small and abstract-only. It measures neither independently reproduced experiments nor novelty, real conference acceptance, or full-text citation support. The writer and independent judge may share pretraining biases. Repeat matched experiments and use human review before interpreting changes as quality improvements.

Extend `cases.json` with new questions, raw materials, provided sources and independently curated mandatory references. Add authentic source snapshots to `corpus.json`; retain original URLs, dates and snapshot scope. Do not put expected answers or evaluator judgments into writer materials. For full-text or unpublished-material benchmarks, version the schema and evaluation protocol explicitly.
