# ERNIE matched writing benchmark, third run

V3 tests the fixes identified from the failed v2 continuation. It retains the
same ten development cases, eight frozen abstract sources, ERNIE writer model,
3,000-word target, 80 requests and 250,000-token allowance per case, 180-second
model-step deadline, and 20-minute case deadline. Labs and single-pass use the
same frozen runtime and captured initial token memory. No historical result is
overwritten or merged into the v3 completion counts.

Artifacts:
`python-app/benchmarks/labs/results/20261204-ernie-matched-writing-v3/`.
Runtime snapshot SHA-256:
`abe6911a2f664745f7fea92de48aabb6998e4609e33e4286a9c2edf20f38aff3`.

## Repairs under test

- 429 responses retain their actual request count and unknown token allowance.
  Retries respect `Retry-After`, or wait 30 then 60 seconds. A wait that cannot
  fit the original model-step deadline stops that retry.
- A provider error embedded in HTTP 200 is reported as a provider failure,
  including when partial content is present. Its bounded diagnostic is redacted.
- Complete-article checks recognize an exact section heading followed by a
  descriptive parenthesis. One-section generation/revision contracts remain
  strict, and duplicate canonical headings are still reported.

The original reasoning allowance and separate response/429 retry capacities
from v2 remain active. No missing token receipt is converted into zero usage.

## Offline verification

The final targeted regression run passed 182 tests and 18 subtests, covering
writer recovery, request deadlines, accounting, English/article validation,
relay failures, long runs, benchmark provenance, matched comparisons and saved
evaluation inspection. An earlier run had one timing-sensitive 80 ms worker
test fail; it passed in isolation and in the final combined run. Source files
compile and the whitespace diff check passes.

## Live run

The complete matched suite was started with 784 crew requests remaining. The
continuation runner executes one pair at a time in separate processes and
validates saved artifacts before advancing. Progress and per-request response
diagnostics are retained in the study folder. A two-minute progress automation
is active during execution.

## Observed results and pause

V3 was paused after repeated Labs budget-admission failures. Its continuation
supervisor was stopped without terminating the current pair. Orca subsequently
restarted while the third baseline attempt was in flight; no benchmark process
remained after restart. That interrupted attempt remains pending, with its sent
request reservation retained. It is not counted as a completed or failed case.

| Variant | Recorded cases | Completed | Failed | Pending out of ten |
|---|---:|---:|---:|---:|
| Labs | 3 | 0 | 3 | 7 |
| Single-pass | 2 | 2 | 0 | 8 |

All three recorded Labs failures were production token admission failures:
12 requests / 335.58 seconds for `attention-sparse`, 9 / 319.02 for
`attention-dense`, and 11 / 301.00 for `retrieval-sparse`. The first Labs case
retained six body sections and a 2,797-word partial draft. Its eight measured
responses consumed 88,491 tokens; four unknown 429 responses retained 157,200
tokens of allowance, leaving 4,309 tokens. Unknown allowance is not measured
consumption, and an incomplete draft is not a successful output.

The completed baseline drafts contain 4,409 and 3,734 words. They each used one
request (54.53 / 43.12 seconds; 15,239 / 13,372 measured tokens), included both
required sources, and passed the recorded structural checks. Source inspection
still found unsupported interpretations: a speedup scaling claim across
unmatched tasks, an inferred logical contradiction between compatible claims,
and a softmax/exactness assertion attributed to the Transformer abstract, which
does not state those details. Seven literal passage/source bindings are retained
in two `review_checks` notes. This is a selected coding-assistant inspection,
not an exhaustive or human review, and assigns no quality grade.

`analysis-before-reasoning-pacing-fix/` contains the verified partial analysis.
Its aggregate usage covers recorded cases only; the interrupted pending baseline
request is additional unknown consumption. No general quality or preference
conclusion is inferred from these data.

## Follow-up repairs

The writer previously capped learned total-output hints by twice the short
answer target. Reasoning requirements are now learned separately, including
reasoning-only or truncated responses, and remain bounded by model/context/run
caps. A provider delay learned from 429 is carried into subsequent writing
sections. The survey prompt no longer requires contradictions to exist, and
both writers receive explicit rules for logical contradiction and matched
scaling evidence. These repairs passed 160 tests and 18 subtests and will be
evaluated in a separate frozen v4 run with unchanged model and budgets.
