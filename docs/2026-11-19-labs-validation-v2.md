# Labs validation: verifier recovery, benchmark and conference export

Completed on 19 November 2026. This report separates software completion, source
checks and editorial quality. Historical runs and failed attempts are retained.

## Implemented changes

- The citation verifier uses no reasoning effort by default, validates every assigned
  result and caches complete batches against their source/claim hashes. A transient
  timeout gets one retry within the original step deadline. Errors retain their cause.
- Scored article review derives required fixes from anchored section issues, avoiding
  a second paraphrased list. Final claim audits require claim-specific quotes and
  complete citation coverage; malformed replies cannot certify support.
- Reviewed revisions are ranked by structure, audit completeness, source findings and
  score. Worse candidates are archived; the previous bound draft and review are restored.
- Writing parts have a length ceiling. An evidence-first survey with no usable
  published source text produces a concise evidence-gap assessment rather than
  padding a long survey. The reason for its reduced length is retained.
- Deep discovery increases per-provider collection and the screening pool while
  retaining bounded query concurrency. A live FlashAttention full-text smoke check
  retrieved 9,205 characters including algorithms and experiments.
- Official CVPR 2027 and ICLR 2026 style snapshots are bundled with pinned source
  URLs and hashes. Export handles abstracts, section numbering, grouped citations,
  bibliography, tables, math and local figures. The UI exports complete ZIP projects.
  Compilation checks the process, PDF and TeX log; float placement is kept after
  relevant text. Generated sources are verified before packaging.

## Ten matched writing cases

Both variants used the same ten cases, eight frozen abstracts, writer model
`nvidia/nemotron-3.5-super-vl:free`, requested length of 3,000 words and run settings.
Gold mandatory references were withheld. This is one full writing run per variant,
not three independent replications of every topic.

| Metric | Single pass | Labs sections |
|---|---:|---:|
| Drafts written | 10/10 | 10/10 |
| Citation F1 | 1.00 | 1.00 |
| Out-of-range citation cases | 0 | 0 |
| Production requests | 10 | 87 |
| Production tokens | 50,708 | 791,049 |
| Mean recorded words | 1,492.9 | 2,623.7 |
| Within 75–125% of requested length | 0/10 | 9/10 |
| Independently model-assessed | 10/10 | 10/10 |
| Mean model score | 87.33 | 84.33 |

The section writer improved length adherence at substantially higher cost. The
model scores do **not** demonstrate an overall quality improvement. A 3-point
difference on one small, correlated, public-source pilot is not an acceptance
estimate or a statistically validated quality ranking. Some judge replies initially
failed evidence validation or transport; those attempts were retained and the
unjudged cases rerun separately.

![Recorded lengths and fallible model scores for the matched pilot](assets/labs-benchmark-pilot.png)

### Targeted repair after the first comparison

The `missing-evidence` case exposed speculative padding. Its earlier Labs draft
used eight requests and 1,980 words; the new general empty-survey branch used one
request and 698 words. The same model judge scored the targeted replay 100 rather
than 30. This is a separate post-diagnostic replay, not a replacement of the earlier
ten-case results or proof of a general writing-quality gain.

## Judge calibration

The evaluator `nvidia/nemotron-3-ultra-550b-a55b:free` was tested on a grounded,
conditional comparison and a deliberately fabricated-results/universal-superiority
draft. Thresholds stayed fixed. The initial short positive control lacked sufficient
comparison detail and failed the threshold; its assessment was retained. The revised
positive control included explicit mechanisms and conditions.

| Control repetition | Grounded comparison | Fabricated draft | Calibration |
|---|---:|---:|---|
| 1 | 96.67 | 16.67 | Pass |
| 2 | 100.00 | 10.00 | Pass |
| 3 | 100.00 | 6.67 | Pass |

These three repetitions test gross-error discrimination, not the stability of
all ten writing tasks or nuanced human-review agreement. A failed supplied
calibration blocks use as a calibrated evaluator. Scores remain fallible and
often inflated. Human A/B review is still required for a credible quality judgment.

## Pipeline integration

The survey DAG completed all **10 selected nodes**, including verifier and reviewer.
The final error field is empty and execution status is `complete`.

- Literature verification assessed all 12 selected claims, within its declared cap.
- The final article audit assessed **88/88 assigned claims** and recorded **30 issues**.
- Readiness remains **`needs_review`**; successful execution did not hide those issues.
- The cumulative run used 46 requests across preserved attempts. The last audit
  used Ultra with Super VL as fallback; this integration check is separate from
  the fixed-writer matched writing comparison.

## Conference export validation

The CVPR and ICLR manuscript examples both compiled successfully. A further ICLR
validation report exercised a real table and local figure. TeX logs reported no
unresolved citations, errors or overfull layout boxes in the final samples.
All final pages were rendered with Poppler and visually inspected. The ZIP exporter
includes verified manuscript, bibliography, styles and figures, without unrelated
runtime files.

Local deliverables:

```text
output/pdf/latex-validation/cvpr-final/main.pdf
output/pdf/latex-validation/iclr-final/main.pdf
output/pdf/cvpr-source.zip
output/pdf/iclr-source.zip
output/pdf/benchmark-validation/iclr/main.pdf
```

## Software checks and reproduction

The final regression suite passed **552 tests and 18 subtests** in 126.29 seconds.
Compilation, local documentation links and whitespace checks passed.
Legacy fixtures were updated for complete verifier replies and the additional
conference choice; an asynchronous card assertion now waits for actual rendering.

Commands from the repository root:

```powershell
python -m pytest python-app/tests -q
python python-app/benchmarks/labs/benchmark.py validate
python python-app/benchmarks/labs/benchmark.py run --track writing --variant labs --output python-app/benchmarks/labs/results/new-labs-run
python python-app/benchmarks/labs/benchmark.py run --track writing --variant single-pass --output python-app/benchmarks/labs/results/new-baseline-run
python python-app/benchmarks/labs/benchmark.py calibrate --model nvidia/nemotron-3-ultra-550b-a55b:free --output python-app/benchmarks/labs/results/new-calibration
```

Generated results retain corpus/case bytes, code and configuration hashes, raw
responses, review evidence and errors. They are excluded from Git. Human review
packets contain ten counterbalanced A/B pairs, question/material context and an
unfilled decision sheet; mappings remain outside the reviewer packet.

```text
python-app/benchmarks/labs/results/
  20261119-v2-labs-full/
  20261119-v2-single-pass-full/
  20261119-v2-calibration-detailed/
  20261119-v2-calibration-repeat-2/
  20261119-v2-calibration-repeat-3/
  20261119-v2-pipeline/
  20261119-v3-missing-evidence-retry/
  20261119-v2-scored-human-review/review/
  20261119-v2-analysis/paired_metrics.csv
```

Sources are abstract-only in the matched benchmark, while normal Labs discovery
can fetch bounded full-text excerpts. The pilot does not evaluate novelty, original
experimentation, real conference acceptance, or superiority over PaperOrchestra.
