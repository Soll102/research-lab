# Labs evaluation without internal grades

Labs' weighted run score rewarded completion, internal reviewer marks, citation
coverage, reference identity, QC, experiment presence and length. Those observations
cannot establish manuscript quality on a common 0–100 scale. The weighted scorer
and its live/mock runner are retired.

Internal article and method reviews now return decisions and actionable findings.
Legacy numerical fields are discarded by validators. There is no article score
threshold, method score threshold or numerical publication gate. Bounded revisions
still require actual current-draft anchors and source audits; revision selection
uses recorded evidence/structure defects and unresolved findings. Historical reviews
are archived when the manuscript changes.

Every new native run writes `run_diagnostics.json`. Citation range, source counts,
word count, execution and usage are separate observations. Missing QC, gold labels
or complete usage receipts remain unknown. No independent-quality result is inferred.

The Labs **Benchmark** tab runs all ten frozen LabsPaperBench cases or one selected
case. Writing, discovery and pipeline tracks support Labs and single-pass variants
with explicit per-case request/token/time limits. Production models are pinned on
the Crew instance; benchmark/review/calibration no longer mutate the application's
global role pools. Interrupted suites return nonzero and retain pending cases.

Saved schema-2 suites can be inspected through the tab or:

```powershell
python python-app/benchmarks/labs/benchmark.py inspect path/to/saved-suite
```

Inspection sends no model requests and writes no artifacts. It validates frozen
datasets, reports, registries, generation identities and execution/usage receipts,
then recomputes diagnostics from actual manuscript text. Saved summary scores and
metric fields do not override the recomputation. Citation metrics expose their
numerators/denominators; absent denominators are unmeasured. New production timing
is bound to execution receipts and excludes optional external judging. Historical
unbound elapsed-time fields are not presented as measured production time.

Use matching case selections, frozen inputs, models, code and budgets for both
variants, then create a controlled A/B packet with the existing `compare` command
or Research quality panel. Optional model evaluation requires a different model
from the writer and is labeled an estimate. Different models alone do not establish
independence or semantic accuracy. Blinded human review remains the primary writing
quality evidence; PaperWritingBench provides the larger development/held-out split
and paper-level uncertainty workflow.

The ten-case/eight-abstract fixture is a development regression benchmark. It does
not estimate general scientific correctness, acceptance probability or hidden-test
accuracy. No live quality result follows from offline software tests.

Workflow version 4 prevents old score-based checkpoints from resuming under a
different review contract. Keep their drafts and start a fresh run. Historical
benchmark bundles remain available for explicit descriptive comparison; verified
inspection requires schema-2 receipts.
