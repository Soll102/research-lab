# Benchmark and research-lab workflow audit

19 November 2026. Scope: the current working tree, preserved LabsPaperBench
artifacts, and the public PaperOrchestra implementation. This audit did not call
a model, rerun experiments, alter historical results, or replace the pipeline.

## Verdict

**Labs is a credible evidence-first drafting foundation, not yet a validated
ideas-and-experimental-logs-to-conference-paper framework.**

- The frozen benchmark is useful for regression testing, but contains no supplied
  local measurements. It cannot validate experimental-log interpretation.
- Saved manuscript, registry and dataset hashes pass the new read-only audit.
- The writing pilot is not a verified controlled ablation: generation hashes differ
  in `crew_deep.py`, and the Labs run resumed under additional changed code.
- Longer drafts are the clearest observed improvement. Semantic quality and
  independent human preference remain unestablished.
- The current DAG and conference exporter are reusable. The missing foundation is
  a typed, traceable research-materials contract, not more writer prompts.

The proposed framework and acceptance criteria are in
[Ideas + logs → conference draft](superpowers/specs/2026-11-19-ideas-logs-to-paper.md).
That document is a proposal, not a description of newly implemented functionality.

## Evidence and reproduction

Inspected production modules:

| Concern | Files |
|---|---|
| Scheduling and experiment policy | `python-app/core/crew_graph.py`, `crew_protocol.py` |
| Attached inputs and bounded context | `python-app/core/crew.py`, `workspace.py`, `crew_context.py` |
| Discovery and manuscript planning | `python-app/core/crew_literature.py`, `crew_manuscript.py`, `crew_deep.py` |
| Measurements and evidence | `python-app/core/crew_results.py`, `crew_report_contract.py` |
| Conference output | `python-app/core/crew_latex.py` |
| Evaluation | `python-app/benchmarks/labs/benchmark.py`, `data/cases.json`, `data/corpus.json` |

Saved evidence under `python-app/benchmarks/labs/results/`:
`20261119-v2-labs-full`, `20261119-v2-single-pass-full`,
`20261119-v2-pipeline`, and
`20261119-v2-scored-human-review/review/decisions.json`.
These local benchmark outputs are excluded from Git; historical prose reports
are not substitutes for the underlying artifacts.

Run from the repository root; all commands below are offline:

```powershell
python python-app/benchmarks/labs/benchmark.py validate
python python-app/benchmarks/labs/audit.py python-app/benchmarks/labs/results/20261119-v2-labs-full python-app/benchmarks/labs/results/20261119-v2-single-pass-full --output output/research-lab-audit/fresh-writing-audit.json
python python-app/benchmarks/labs/audit.py python-app/benchmarks/labs/results/20261119-v2-pipeline --output output/research-lab-audit/fresh-pipeline-audit.json
python -m pytest python-app/tests/test_labs_artifact_audit.py -q
```

The new `audit.py` has no production, Qt, model or network imports. It checks
frozen-input, manuscript and registry hashes; fixture/result coverage; source
text consistency; saved judge-score arithmetic and manuscript binding; pipeline
completion accounting; and code/harness comparability. It reports review gaps
without repairing scores or certifying semantic support. An explicit output file
is created exclusively; existing files are not overwritten. Exit 1 means an
integrity/configuration error. Exit 0 can still contain warnings and an unverified
ablation; inspect `controlled_ablation_verified` separately.

Local audit outputs:

- `output/research-lab-audit/20261119-artifacts-v2.json`: writing pair;
  zero integrity errors, six Labs warnings and seven single-pass warnings.
- `output/research-lab-audit/20261119-pipeline.json`: one recorded complete case,
  zero integrity errors, four warnings, no separate model assessment.

The existing regression suite passed **552 tests and 18 subtests** in 160.24s.
The new auditor passed **16 tests**. Dataset validation confirms 10 cases and
8 sources with the same SHA-256 values as both saved writing manifests.
The final full suite, including the auditor, passed **568 tests and 18 subtests**
in 131.69s.
No fresh live writing or independent scientific experiment validation is claimed.

## Recomputed pilot observations

These totals were read/recomputed from the preserved `results.json` case rows,
not inferred from report length or model preference.

| Observation | Single pass | Labs sections |
|---|---:|---:|
| Recorded completed writing cases | 10/10 | 10/10 |
| Model-assessed cases | 10/10 | 10/10 |
| Citation identity F1 | 1.00 | 1.00 |
| Production requests | 10 | 87 |
| Recorded production tokens | 50,708 | 791,049 |
| Mean recorded words | 1,492.9 | 2,623.7 |
| Within 2,250–3,750 words for a 3,000-word target | 0/10 | 9/10 |
| Mean fallible model score | 87.334 | 84.334 |
| Filled human preference decisions | 0/10 pairs | 0/10 pairs |

Labs consumed about **15.6×** as many recorded tokens. This is a useful cost and
length observation, not a causal scientific-quality result. Sparse/dense pairs
share topics and sources; ten rows are not ten independent research domains.
Short evidence-gap responses should not be punished merely for avoiding padding.

The pipeline integration artifact records `execution_status: complete`,
`readiness.state: needs_review`, and **88 assessed article claims with 30 issues**.
It used both Super VL and Ultra across recovery attempts. That demonstrates
honest status separation on one survey run, not suite-wide empirical reliability.

## Benchmark findings

### High priority: controlled comparison is not established

The two original writing manifests have different `crew_deep.py` hashes:

```text
Single pass: 42851f0f01a31d89cc3a0c3decb214c38f5cc8396bd4d0596614ebae27d9dbfb
Labs:        a5e0ce58bacecfc82a36bfcf4ffd25c58d9b9f74e5706e60ed32624f01b5a5e7
```

The Labs resume segment also records changes/additions in exporter, polish and
UI code. These changes need not all affect drafting, and a deep-writer change
may not affect a single-pass run. Nevertheless, identical generation code and
per-case revision attribution have not been demonstrated. `compare()` currently
checks settings and input identities, not generation-code equivalence.

**Action:** pin the harness plus relevant production/dependency versions; bind
each case to its generation revision; prohibit mixed-generation resumes in
controlled comparisons. Preserve this pilot as descriptive historical evidence.

### High priority: no raw-log or empirical-paper benchmark

All ten cases explicitly lack local experiments or measured logs. The `pipeline`
track disables experiment execution. Eight abstract snapshots over familiar
attention, retrieval, adaptation and quantization topics provide narrow coverage.
Regex concepts and citation identity can saturate without testing factual detail.

**Action:** keep v1 unchanged; add a separately versioned material-ingestion and
log-to-manuscript suite with fixed raw logs, deterministic calculations,
contradictory/failed trials, and full-text evidence. Do not relabel abstract-based
writing scores as research-lab performance.

### High priority: independent grading is still weak evidence

`judge_result()` requires six scores but only one or more anchored findings in
total. A finding labeled supported can have `source_id: null`; editorial and
scope observations may legitimately have no paper source, so this is not proof
of fabrication. It does mean a supported-looking grounding observation is not
necessarily a source-grounded scientific judgment. The auditor flags three Labs
and five baseline cases for manual inspection of this pattern.

One concrete scope error appears in the baseline attention-sparse assessment:
the draft attributes quadratic attention complexity to reference [1], the
Transformer paper, while its frozen abstract does not state that fact. The fact
appears in the FlashAttention abstract, but that is not the cited source. The
judge awarded all axes 5/5. This is an attribution failure relative to the frozen
evidence, not a claim that quadratic complexity is scientifically false.

Calibration distinguishes two grossly different controls, on a topic also used
for evaluation. Revising the positive control after feedback is development,
not a held-out validation of the judge. All ten human decisions remain null.

**Action:** require axis coverage, distinguish editorial observations from
source-grounded findings, add held-out subtle attribution/counterfactual controls,
and collect counterbalanced human review before ranking quality.

### Medium priority: artifact and scoring edge cases

These are code-inspection findings; production behavior was not changed in this audit.

| Location | Risk | Required follow-up |
|---|---|---|
| `evaluate()` | Invalid citation indices are removed before citation F1; invalid references can coexist with a perfect F1. | Penalize invalid identities or make validity a separate mandatory gate. |
| `run(... --resume)` | Only saved report hashes are checked before case reuse, not registry hashes. | Validate both immutable scored artifacts before reuse. |
| `rescore()` | Rebuilds metrics and restores pipeline execution status only if a top-level `cases/<id>/run.json` exists; nested attempt outputs can lose execution status and incorrectly regain completion. | Preserve frozen execution status and use an explicitly bound attempt record; fail closed if unknown. |
| `compare()` | Reads manuscript files without checking their scored hashes; reviewer packets omit each draft's numbered source registry. | Preflight immutable hashes and include `A.sources.json`/`B.sources.json`, especially when discovery selections differ. |
| `run()` manifest | Hashes `core/*.py`, but not the generating benchmark script or environment. | Pin harness and dependency provenance; do not confuse later evaluator hashes with generation hashes. |

The auditor detects relevant integrity/provenance symptoms without mutating
historical results. It does not claim to repair these production paths.

## Current pipeline versus the desired framework

| Capability | Current evidence | Gap |
|---|---|---|
| Ideas and notes | User-attached text snapshots and hashes | Files lack typed idea/log/measurement roles and validation contracts. |
| Experimental logs | `.log`, JSON and CSV can be attached as bounded text | No first-class ingest-existing-results mode; execution-disabled prompts describe literature-only work. |
| Numerical results | Complete metric packets, deterministic tables, bound verification receipts | Depends on populated `crew.results`; specialized group/turn/setup verification is not a general log-ingestion system. |
| Literature and story | Targeted discovery, citation map, argument plan, abstract after body | Full-text coverage and interpretation remain bounded/fallible. |
| Review and recovery | Assigned-claim audit, readiness, resumable DAG, bounded revisions | Human scientific review and cross-project research history need explicit contracts. |
| Venue output | Pinned styles, local figures, checked TeX compilation and ZIP packaging | Venue constraints are primarily export-time; no demonstrated venue-aware writing/page-budget loop or plot-data lineage. |

## PaperOrchestra: what to adopt, what not to infer

Reference inspected at public commit
[`d9bae997e793a015ed38bb1605be9eb58c00284f`](https://github.com/google-research/paper-orchestra/tree/d9bae997e793a015ed38bb1605be9eb58c00284f).
The [CLI](https://github.com/google-research/paper-orchestra/blob/d9bae997e793a015ed38bb1605be9eb58c00284f/paper_writing_cli.py)
accepts raw-material and template directories. Its
[writer](https://github.com/google-research/paper-orchestra/blob/d9bae997e793a015ed38bb1605be9eb58c00284f/methods/paper_writer.py)
feeds idea and experiment-log files plus conference guidelines into outline,
literature, section-writing and bounded refinement stages. A separate plotting
workflow exists. Its README says the evaluation dataset is not included.

Adopt the **materials-first, venue-aware workflow** and iterative manuscript
refinement. Retain Labs' stronger explicit provenance, immutable attempts,
execution permissions and honest readiness separation. Do not infer published
benchmark parity, scientific validity, or submission readiness from matching
agent names or successfully compiling a PDF. No upstream code was copied.

## Recommended order

1. Fix comparison/resume/scoring integrity paths and freeze a clean evaluation protocol.
2. Add typed materials ingestion and a distinct existing-results paper mode.
3. Validate numbers, denominators, units, conditions and plot lineage mechanically.
4. Connect the venue profile to manuscript planning and the compile/review loop.
5. Evaluate held-out raw-material projects with human review and matched cost reporting.

The release claim should remain **traceable conference-format draft**, not
automatically scientifically validated or submission-ready research.
