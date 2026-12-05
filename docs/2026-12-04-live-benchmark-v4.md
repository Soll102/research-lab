# ERNIE matched writing benchmark, fourth run

V4 is a separate frozen follow-up after three Labs cases in v3 stopped at
conservative token admission. V2 and v3 artifacts remain intact; v3 is paused.
V4 uses the same ten-case/eight-abstract development dataset, ERNIE 5.5 Flash,
3,000-word target, 80-request and 250,000-token per-case caps, 180-second
model-step deadline, and 20-minute per-case deadline. Labs and single-pass use
matched inputs, code, budgets and captured initial token memory.

Artifacts:
`python-app/benchmarks/labs/results/20261204-ernie-matched-writing-v4/`.
Frozen runtime SHA-256:
`60f5b156495cdae1a2107eccefae1ee6e82ffdfa38b6d5322f4289bb9207e586`.

## Why another matched run

V3 recorded three Labs failures and two completed baselines. Each Labs failure
ended at production token admission after 12, 9 and 11 requests. On the first
Labs attempt, eight request receipts had measured usage (88,491 tokens); four
429 receipts lacked usage and retained 157,200 tokens of allowance, leaving
4,309. The latter is an admission reservation, not a measurement of provider
consumption. A fourth baseline case was in flight when the prior runtime
restarted; it remains unrecorded with its sent-request reservation retained.

The v3 repairs under test in v4:

- Learn writer reasoning usage separately from the target answer allowance,
  including when the prior response contained reasoning but no answer.
- Carry a conservative 429-derived per-model request gap into subsequent
  writing sections, without changing any request/token/time cap.
- Ask for evidence-established contradictions and matched-condition scaling
  claims rather than requiring an apparent disagreement or trend.

The existing `Retry-After` handling and unknown-receipt accounting are unchanged.

## Offline regressions before v4

Writer recovery, pacing, deadline, accounting, article-language, long-run and
Orchestra writing tests: **160 passed, 18 subtests passed**. The new tests
include reasoning-only/truncated output followed by a short section, a learned
429 delay carried across section requests, and a delay too long for the next
deadline. Existing rate-limit tests retain unknown sent-request reservations.
Source compilation and the whitespace diff check passed.

## V4 observed progress

The first pair passed provenance preflight for both variants:

| Variant | Case | Words | Requests | Seconds | Required-citation recall |
|---|---|---:|---:|---:|---:|
| Labs | attention-sparse | 3,152 | 9 | 261.75 | 1.0 |
| Single-pass | attention-sparse | 3,522 | 1 | 47.64 | 1.0 |

Both saved manuscripts passed the structural checks and cited all required
source identities. Labs had eight measured receipts (89,727 known tokens) and
one 429 receipt with unknown usage; 40,633 tokens of allowance remain reserved
for that request. The reported remaining admission allowance is 119,640. These
reserved tokens are not measured consumption, and total actual usage is unknown.
The single-pass receipt measured 14,972 tokens.

Selected source checks for both attention-sparse drafts are retained in
`review_checks/`. The Labs draft correctly avoids inferring a sequence-length
speedup trend or a logical contradiction from unlike outcomes. A selected
baseline conclusion recasts the source's qualified claim that approximate
methods **often** fail to yield wall-clock speedup as a broad insufficiency
statement. This can also be read as absence of a guarantee, so the note records
a wording concern rather than an established factual error. Retaining the
qualifier would preserve the source's narrower scope. These are selected checks
by a coding assistant, not exhaustive or human review; no quality score is
assigned. Four excerpt transcriptions were corrected to literal manuscript
substrings before analysis; all 14 report/source checks now validate.

## Final partial results

V4 stopped after two recorded cases per variant. Labs completed one and failed
one; single-pass completed both. Eight cases per variant were not run, and no
runner remains active for v4.

| Variant | Case | Status | Completed words | Requests | Seconds |
|---|---|---|---:|---:|---:|
| Labs | attention-dense | Token admission exhausted | — | 9 | 267.64 |
| Single-pass | attention-dense | Completed | 4,548 | 1 | 49.53 |

The failed Labs case saved four body sections but no completed benchmark
manuscript. Five receipts had measured usage totaling 58,530 tokens; four 429
receipts lacked usage and retained 164,231 tokens of allowance. Only 27,239
tokens of allowance remained, insufficient to admit the next full request.
Across both Labs cases, the measured receipt subtotal is 148,257 tokens, with
204,864 tokens of retained allowance for five unknown-usage requests. Total
actual Labs usage is unknown. Both baseline receipts are measured and total
30,115 tokens.

Verified artifacts:

- `analysis-final-partial/REPORT.md` and `analysis.json`: diagnostics for all ten
  selected cases, keeping unrun cases pending and failed drafts distinct from
  completed manuscripts.
- `comparison/`: a hash-verified blinded packet for `attention-sparse` only.
  `attention-dense` is incomplete; the remaining pairs are pending. All human
  decisions are blank. Generation conditions match within v4; actual token
  consumption is not certified as matched and Labs usage is incomplete.
- `review_checks/`: three notes with 14 literal source/manuscript checks.

The user subsequently authorized a 1,000,000-token per-case cap. That follow-up
is a separate v5 study; the v4 runtime, protocol and raw generation results are
retained unchanged.

Citation identity, structure and completion are diagnostics, not a semantic
quality score. No human preference, acceptance probability or independent
scientific-quality conclusion is inferred.
