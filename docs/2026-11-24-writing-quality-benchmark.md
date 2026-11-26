# PaperWritingBench integration — 24 November 2026

The accepted scope is a separate writing-quality benchmark using the official
200-paper PaperWritingBench release, not another synthetic writing score. Existing
LabsPaperBench/LabsResearchBench datasets and historical results stay unchanged.

## Protocol

- Pin official revision `fbcfcafd042184ca954954b08dfcb92bd7942b51`, the archive's
  full SHA-256, metadata Git blob and dataset card. Acquisition is explicit.
- Freeze a venue-stratified 20-paper development pilot before generation; reserve
  the other 180 papers for held-out evaluation. Sparse/dense/repeated drafts of a
  paper are not independent samples. Public-paper memorization remains possible.
- Writer inputs contain only the chosen idea and experimental log. The archive
  also contains original PDFs and ground-truth citation judgments: neither is a
  production input. Do not manufacture typed measurements from prose logs.
- Use actual native Crew writing paths, with experiments disabled, fixed supplied
  source evidence and persistent finite request/token/deadline budgets. No silent
  adapted-engine fallback, provider discovery or evaluator input leakage.
- Freeze blinded Markdown A/B packets with the same raw materials and source bank.
  Compare argument, clarity, flow, synthesis, evidence presentation and concision.
  Grounding remains a separate human judgment against supplied evidence.
- Human judgments are named, explicitly submitted and exact-asset-bound. Keep
  disagreement, missing judgments and incomplete outputs visible. Model judgments
  are not human votes; no publication-readiness score is inferred.
- Report completion and resource use separately from human preference. Confidence
  intervals resample paper clusters, not reviewer votes or repeated drafts.

## Verification boundary

Integration work and the small integration pilot are offline. No live generation,
paid judge, dependency/container setup or genuine human vote is authorized by this
implementation. A live evaluation needs an explicit budget and independent human
reviewers. Fakes may verify software contracts, never establish manuscript quality.

## Primary sources

- Official dataset: https://huggingface.co/datasets/yiwen-song/PaperWritingBench
- Paper and human/autorater analysis: https://arxiv.org/html/2604.05018v1#S5.SS4
- The dataset card declares Apache-2.0; original paper/figure licensing is not
  independently established here and those assets are not redistributed.

## Implementation and offline pilot

Added `python-app/benchmarks/paper_writing/` with explicit fetch/prepare/validate,
native live generation, immutable run receipts, blinded packet creation, named
human review submission and compatible-batch reporting. The implementation guide
is `python-app/benchmarks/paper_writing/README.md`.

The official archive was downloaded and its complete SHA-256 checked. Metadata
and card identities were verified against the pinned Git blobs. The actual
20-paper development inputs are frozen under
`python-app/benchmarks/paper_writing/results/pilot-inputs-20261124/`; study identity:
`a3c05413a0fc51fc7900fc418914607d31ea85d37ea032575b5ae9babeb81b39`.
The partition reserves 180 other papers. The raw archive/cache and generated
study folders are excluded from Git, not vendored into the application.

Frozen upstream SHA-256 values:

- metadata: `3946ceef283d737230c90317f49039bafe8ba04b88fb443c15d151da9176791c`
- card: `6ef8d0760c686d49df8243124823d5ac456aba09849d2957217b63b74ed75706`

Offline validation passes on the real pilot. Original LabsPaperBench and
LabsResearchBench validation also passes with unchanged dataset hashes. There
were **zero live model requests and zero actual human votes** in this integration.

Focused regression after final CLI failure/credential-redaction coverage:
**40 new benchmark tests plus 28 existing leaderboard UI tests passed** (68 total).
The first full run before final hardening:
**917 passed, 2 skipped, 18 subtests passed**, 172.27 seconds; XML retained at
`output/paper-writing-integration-20261124/full-pytest.xml`. The final full run is
recorded separately when it completes, not assumed from the earlier count.

The next full run retained one intermittent existing leaderboard reflow failure
at 414 pixels: **919 passed, 1 failed, 2 skipped, 18 subtests passed**, 173.63 seconds.
It is preserved at `output/paper-writing-integration-20261124/final-pytest.xml`.
All 28 leaderboard checks passed in the focused follow-up, with no UI code or
assertions changed. A further full verification uses a fresh XML, not an overwrite.

Final full verification on the completed implementation: **921 passed, 2 skipped,
18 subtests passed**, 177.21 seconds. Evidence:
`output/paper-writing-integration-20261124/release-pytest.xml`. The earlier UI
failure remains retained; the passing rerun does not prove the timing issue is
resolved. No test was removed or weakened to obtain the final result.

Testing exposed Windows ZipInfo normalization of external backslash/NUL names;
the importer now validates the original directory-entry name too. Three final
regression tests initially failed before manifest-level projection/case bindings
and normalized reviewer-name counting were tightened. Snapshot-only input edits,
duplicate review batches and accidental name aliases cannot silently inflate the
reported evidence. Reviewer identity/independence is still not authenticated.

### Remaining evaluation work

1. Curate frozen supporting-source text for each pilot case, excluding the target
   paper under all aliases; no source bank is inferred from upstream gold.
2. Authorize a specific live generation budget and generate matched Labs/single-pass
   drafts. The current native attachment path does not turn prose logs into an
   approved numeric registry, which must remain visible in the evaluation.
3. Recruit qualified independent reviewers, gather blinded judgments and retain
   disagreement. No script can replace those missing humans with invented votes.
4. Freeze the final code/protocol before running the held-out split; keep any
   development results separate. Assess rendered-PDF layout separately.
