# LabsPaperBench

**A reproducible development benchmark for source-grounded research writing.**

LabsPaperBench follows PaperOrchestra's useful separation of the writing task from experiment execution. It evaluates the actual Labs implementation against a single-pass ablation using matched inputs and model settings. It does not implement or claim to outperform PaperOrchestra itself.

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
python python-app/benchmarks/labs/benchmark.py validate
python -m pytest python-app/tests/test_labs_paper_benchmark.py python-app/tests/test_orchestra_writing.py -q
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
| `--tokens` | 100000 | Per-case production prompt + completion token cap, retained across resume |
| `--step-seconds` | 90 | Model-step timeout |
| `--minutes` | 15 | Per-case production wall-clock limit |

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

Use a distinct model where possible:

```powershell
python python-app/benchmarks/labs/benchmark.py review python-app/benchmarks/labs/results/labs-a --model nvidia/nemotron-3-ultra-550b-a55b:free
python python-app/benchmarks/labs/benchmark.py review python-app/benchmarks/labs/results/single-a --model nvidia/nemotron-3-ultra-550b-a55b:free
```

Review uses the current frozen manuscript and source registry, with their hashes checked first. Earlier assessments and raw attempts are retained. A judge receives one corrective turn after malformed evidence or scores; invalid final responses produce a null score and a recorded error. A transport failure does not become an accepted assessment.

Calibrate a model before using its scores:

```powershell
python python-app/benchmarks/labs/benchmark.py calibrate --model nvidia/nemotron-3-ultra-550b-a55b:free --output python-app/benchmarks/labs/results/my-calibration
python python-app/benchmarks/labs/benchmark.py review python-app/benchmarks/labs/results/labs-a --model nvidia/nemotron-3-ultra-550b-a55b:free --calibration python-app/benchmarks/labs/results/my-calibration/calibration.json
```

Rubric 3 uses six separately retained controls: a grounded conditional comparison,
a combined fabrication, swapped source attribution, fabricated local numbers,
suppressed limitations and an unmatched hardware ranking. Calibration requires a
20-point grounded-versus-combined-fabrication margin, a competent grounded score,
and low scores on the corresponding adverse axes. Calibration must match the
current model and rubric; a failed supplied calibration blocks review.
Passing these obvious controls does not establish nuanced scientific-review accuracy.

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

Each axis is scored 0–5 and needs its own recorded finding; totals are scaled to
0–100. Findings declare `source_claim`, `editorial` or `evidence_gap`, with a
message and literal manuscript excerpt. Supported source claims need a matching
source identity and verbatim frozen quote. Editorial/gap findings cannot assert
verified scientific support. `material_claim` requires Release 2 and is currently
rejected. Invalid or partial replies stay unjudged. Model judgments remain
fallible and are not acceptance probabilities.

The judge selects exact manuscript/source references from a saved evidence bank rather than retyping quotations. Valid references establish provenance, not calibration. The [initial smoke report](../../../docs/2026-11-19-paper-writing-benchmark.md) records equally high grades for both writing variants; those grades do not demonstrate a quality improvement.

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
