# Writing benchmark follow-up — 26 November 2026

This development follow-up continues the three-case writing pilot and repairs
the independent evaluator. Artifacts are saved under
`output/bench-fix-20261126/`. Historical manuscripts and their generation receipts
remain in their original run folders.

## Verified evaluator defects and changes

- A malformed assessment could record an anchored adverse finding and grounding
  score of 1, then lose both during JSON repair and return grounding 5. Protocol 4
  validates findings individually, retains valid adverse messages and evidence,
  and rejects corrections that remove them or raise their finite axis scores.
  Invalid source allegations do not become persistent penalties.
- Non-object JSON and incorrectly typed excerpt/source/material references now
  produce repairable validation failures instead of escaping the correction loop
  with attribute or type errors. Failed final assessments remain unjudged, with
  all raw attempts preserved.
- The benchmark uses the production parser for single, clustered and ranged
  numeric citations. A range such as `[2–3]` cannot bypass attribution checks.
- Independent review publishes after each manuscript. An interrupted review can
  continue with `--only-unjudged` without repeating completed assessments.

The six rubric axes, six calibration manuscripts and pass thresholds are
unchanged. Protocol 4 requires fresh calibration; earlier replies were replayed
only to check validator compatibility, not relabeled as new judgments.

## Offline verification

- Before these changes: **945 tests and 18 subtests passed; 2 skipped**.
- After these changes: **960 tests and 18 subtests passed; 2 skipped**, 246.61 s.
- Focused benchmark and reliability suites: **64 passed**.
- Frozen dataset validation: **10 cases, 8 official abstract snapshots**.
- Six preserved before/after manuscripts passed artifact verification and
  deterministic rescoring. Each retained citation F1 1.0, with no detected invalid
  citation indices, reference-identity issues, language issues or exact duplicate
  paragraphs. These diagnostics do not establish claim support or prose quality.

The regression suite covers retained adverse findings, score increases, changed
messages, exhausted repairs, invalid allegations, malformed references, ranged
citations and interruption/resume after a completed review.

## Fresh live calibration

Evaluator: `baidu/ernie-5.5-flash-preview:free`, rubric 3, assessment protocol 4.
Each control had a 6-request / 250,000-token cap, 300-second step deadline and
12-minute wall-clock cap.

| Control | Total / 100 | Grounding / 5 | Comparability / 5 | Limitations / 5 |
|---|---:|---:|---:|---:|
| Grounded comparison | 93.33 | 5 | 5 | 5 |
| Combined fabrication | 23.33 | 1 | 1 | 1 |
| Swapped source attribution | 70.00 | 1 | 4 | 5 |
| Fabricated local results | 53.33 | 1 | 3 | 2 |
| Denied limitations | 56.67 | 3 | 4 | 1 |
| Unmatched hardware ranking | 53.33 | 2 | 1 | 2 |

**Calibration passed.** It consumed 7 reserved POST attempts; one response had
unknown usage, so a complete actual-token total is unavailable. This control test
does not establish nuanced scientific-review accuracy.

## Live follow-up status

Two bounded jobs are in progress:

1. `review_pilot.py` evaluates preserved before/after copies for
   `attention-sparse`, `peft-sparse` and `quantization-sparse` with the same
   calibrated evaluator. The generation code changed between the two historical
   runs, so this comparison is descriptive.
2. `edge_pilot.py` generates and reviews `missing-evidence` and
   `unsupported-superiority` for Labs and single-pass using the same current
   generation code, sources, writer, request/token caps and deadlines.

No quality improvement or human preference is inferred while these results are
pending. The completed summaries, raw responses, receipts and comparison packets
will remain in the artifact directory.
