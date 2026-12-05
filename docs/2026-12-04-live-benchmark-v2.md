# ERNIE matched writing benchmark, second run

This study checks the production repair after the first live run repeatedly
truncated Labs drafts. It uses `baidu/ernie-5.5-flash-preview:free`, the ten-case
LabsPaperBench development fixture, and both Labs and single-pass drafting.
Each case requests 3,000 words and permits 80 production requests, 250,000 tokens,
180 seconds per model step, and 20 minutes overall. The source runtime, dataset,
initial token memory and generation settings are frozen for both variants.

Artifacts are retained under
`python-app/benchmarks/labs/results/20261204-ernie-matched-writing-v2/`.
The runtime snapshot SHA-256 is
`f31ef201e0f29dbfcd5c24970010f8b82607adc71cf9a1a3a255e3967e37668c`.
The first study and its failed drafts remain in their original folder.

## Handoff verification

At the handoff, the first pair had finished and its process had exited. Both
`attention-sparse` attempts failed, so no writing-quality result exists for them.
The Labs response diagnostics preserve an upstream error inside HTTP 200:
`error_code=502`, `error_message=JSON error injected into SSE stream`, no choices
and no recorded token usage. The baseline request reached its 180-second response
deadline. Missing usage remains unknown rather than a measured zero.

The current source files match the frozen v2 snapshot. Two completed offline test
groups from the prior session were verified from their saved output: 217 tests
and 18 subtests passed in the writer/recovery group; 117 tests passed in the
benchmark/integrity group. Dataset validation confirms ten cases, eight sources,
and the expected source/case hashes. The current diff passes whitespace checks.

## Live continuation

The next pair, `attention-dense`, was resumed using the original frozen runner.
The baseline completed 3,794 words in 62.3 seconds with one request. It cited all
three supplied sources and both required source identities. Selected source
checks are retained in `review_checks/attention-dense-single-pass.json` with
literal manuscript/source excerpts. They cover the Transformer evaluation values,
FAVOR+, FlashAttention tiling and speedup conditions. One attribution caveat is
recorded: the source attributes longer-context quality results jointly to
FlashAttention and block-sparse FlashAttention.

These are selected checks by the coding assistant, not a complete scientific
audit or a human assessment. They assign no numerical quality grade. Valid source
identities and complete mandatory-reference coverage do not establish that every
claim is entailed by the source text.

The Labs attempt then stopped at the production token admission limit after 11
requests and 176.03 seconds. Its seven measured responses consumed 63,858 tokens;
four 429 responses lacked usage and retained 149,352 tokens of allowance. With
36,790 tokens left, the next complete request could not be admitted. Six body
sections and a 2,795-whitespace-word draft remain in the case folder, but no
complete manuscript was produced. No repeated truncation was observed in this
attempt. It remains a failed case.

The frozen v2 structure check also reported a missing `5. Limitations` for the
baseline because its heading included a descriptive nested parenthesis. The
section is present in the saved text. This is a validator false positive; the
frozen v2 diagnostic is preserved rather than silently relabeled.

V2 is paused at two recorded cases per variant: Labs 0 completed / 2 failed;
baseline 1 completed / 1 failed; eight cases per side remain pending. The analysis
is saved in `analysis-after-second-pair/`. Generation changes will be tested in a
new v3 study with matched conditions. No writing preference, acceptance
probability or independent quality conclusion follows from the partial v2 run.
