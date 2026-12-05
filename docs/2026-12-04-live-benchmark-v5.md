# ERNIE matched writing benchmark, fifth run

The user authorized a **1,000,000-token per-case admission cap** for both Labs
and single-pass, replacing the proposed 500,000-token follow-up. V5 isolates
that change from v4: the exact frozen runtime, model catalog, ten development
cases, eight abstract snapshots and captured initial token memory are retained.
Each variant still requests 3,000 words, with at most 80 requests, 180 seconds
per model step and 20 minutes per case. This is a new run of every case; v4
outputs are not reused as v5 results.

Artifacts:
`python-app/benchmarks/labs/results/20261204-ernie-matched-writing-v5/`.
Tooling: `tmp/live-bench-20261204-v5/`.

## Motivation and accounting

V4 recorded one completed and one failed Labs case, and two completed
single-pass cases. The failed Labs `attention-dense` attempt retained 164,231
tokens of allowance for four 429 responses with unknown usage. Its measured
receipt subtotal was 58,530 tokens; only 27,239 tokens of admission allowance
remained. The retained allowance is not measured provider consumption.

V5 keeps that conservative accounting: missing usage remains unknown and sent
request reservations are not refunded. A larger per-case cap may reduce
admission failures, but it does not resolve provider rate limits or extend the
time/request limits. The cap is a maximum allowance, not a target consumption.

## Execution and evidence

The runner verifies the inherited runtime and dataset hashes before preparing
the study. Both variants receive the same cap and generation settings. Case
order alternates which variant goes first. Exclusive runner/controller locks
prevent duplicate invocations. The continuation controller stops for inspection
after a token-cap failure, daily quota failure, or two consecutive failed cases
in either variant; failed cases are retained and are not retried silently.

After generation, provenance checks, per-case diagnostics, source-passage checks
and a blinded A/B packet will be saved. Citation identity and structural checks
do not establish semantic correctness or a writing-quality win rate. Human
decisions and independent quality remain unmeasured until reviews exist.

## Preparation verification

V5 was prepared successfully. All 100 runtime files match v4; snapshot SHA-256:
`60f5b156495cdae1a2107eccefae1ee6e82ffdfa38b6d5322f4289bb9207e586`.
The model catalog, dataset, settings, variant order, captured token memory,
3,000-word target, 80-request cap and deadlines also match. The production
token cap is 1,000,000 in both the study protocol and the active Labs manifest
and budget ledger. Exclusive runner-lock rejection and release were verified.
The focused offline regression run passed **74 tests**, covering accounting,
benchmark integrity/comparison and writer response recovery/reliability.

At preparation, the provider quota reported 193 daily requests used and 747
crew requests remaining. That is an initial quota snapshot, not a guarantee of
available throughput. The suite controller is running, and a new monitor sends
progress prompts to the current session every two minutes.

## Initial live checkpoint

At 138 seconds into Labs `attention-sparse`, five requests had produced three
complete responses and two 429 responses. Two body sections were saved. The
measured token subtotal was 30,537; two unknown-usage requests retained 82,071
tokens of allowance, leaving 887,392 for admission. No request was awaiting a
receipt at that checkpoint. No case had finished yet; baseline had not started.
These values describe that initial checkpoint and are not final results.

## First completed Labs output

Labs `attention-sparse` completed in 312.28 seconds with 3,053 words and 11
requests. Provenance preflight passed; the manuscript cited both mandatory
sources and all three cited source identities were relevant. Structural,
language and duplicate-paragraph checks reported no issues. Eight responses
were complete and three were 429 responses; no truncated or empty outcome was
recorded for this case.

The measured receipt subtotal was 85,461 tokens. Three unknown-usage requests
retained 122,210 tokens of allowance, leaving 792,329 for admission. Total actual
usage remains unknown. The first sparse case also completed under v4's 250,000
cap, so this result alone does not establish that the larger cap resolves the
failure observed on `attention-dense`.

Five selected source checks are saved in
`review_checks/attention-sparse-labs.json`. They confirm selected method,
numeric and attribution details, but identify one overstatement: "Evaluation
conditions do not overlap." Broad task categories in the abstracts do not
establish disjoint evaluations; absence of a supplied matched comparison is the
narrower conclusion. This is a selected content finding, not an exhaustive
quality assessment. The generated manuscript and frozen runtime are unchanged.

## Pause after the third pair

V5 is paused after three recorded, completed cases for each variant, with no
recorded case failures. The completed cases are `attention-sparse`,
`attention-dense` and `retrieval-sparse`; seven cases per variant remain unrun.
No runner is active. The user requested exclusion of unreliable models and
continuation of testing. The current production runtime now excludes ERNIE;
the matched follow-up is v6 with Particle-1. V5 raw outputs, frozen runtime and
protocol remain unchanged, and its results are not pooled with v6.

Provenance inspection and final partial analysis are saved under
`analysis-final-partial/REPORT.md`. The three completed Labs drafts total 9,480
words and 31 requests; the baseline drafts total 10,425 words and three requests.
All six pass source-identity and structural diagnostics. Labs has a measured
subtotal of 251,557 tokens plus seven unknown-usage receipts retaining 274,971
tokens of admission allowance; total actual usage remains unknown. Baseline
usage is fully measured at 45,098 tokens. The blinded packet under `comparison/`
contains three ready pairs and seven pending pairs; no review decisions exist.
