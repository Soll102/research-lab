# Particle matched writing benchmark after model exclusion

The user requested removal of repeatedly failing models and continuation of
testing. ERNIE 5.5 Flash Preview is now excluded from the bundled catalog, role
fallbacks, discovery, legacy merging and transport authorization. Offline saved
catalog restoration prunes excluded entries and migrates chat/role selections.
The existing saved chat choice was ERNIE and has been migrated to Particle-1.

Retained response diagnostics across the ERNIE studies v2-v5 contain 29 busy
responses, three empty responses, one timeout and one truncated response. These
are observations of the configured provider route, not an intrinsic model-quality
measurement. The available history does not justify another reliability exclusion.

V5 remains paused after three completed cases for each variant and no recorded
case failures. Its remaining seven cases per variant are unrun. Its runtime,
protocol and raw generation records are retained in their original directory.

## Matched follow-up

V6 uses `particle-ai/particle-1:free`, the next model in the user's existing role
priority order. A fresh validated OpenRouter catalog lists it with zero input
and output price and text-chat capability. The new run freezes the repaired
current source and that catalog; it does not modify v5 or reuse its outputs.

Both Labs and single-pass retain the ten development cases, eight frozen source
abstracts, 3,000-word target, 80 requests and **1,000,000-token per-case cap**,
180-second model steps and 20-minute per-case deadline. They use the same fixed
model and captured initial token memory. Alternating case order and exclusive
runner/controller locks are retained. The controller stops on quota/token-cap
exhaustion or two consecutive case failures for a variant.

Artifacts: `python-app/benchmarks/labs/results/20261204-particle-matched-writing-v6/`.
Tooling: `tmp/live-bench-20261204-v6/`.

Citation identity, structural checks, completion and usage are software
diagnostics. Source correctness and writing preference need separate assessment;
no independent quality score or human decisions are implied.

## Preparation verification

The focused offline regression run passed **203 tests and 18 subtests** across
catalog migration, transport blocking, request deadlines, writer recovery,
long-run/resume behavior, Labs UI, token accounting, provenance and comparisons.
The changed source/tooling files compile and `git diff --check` passes.

All 100 runtime files verify against the new snapshot SHA-256:
`177b41aac1642edebaa656a1e095d43be2b33ea359f1592b1cf28cbc00fe3742`.
Exactly five runtime files differ from v5: budget, config, model_catalog,
model_policy and storage. Generation prompts and writing strategy are unchanged.
The matched conditions and exclusive runner lock passed offline verification.
The captured live catalog gives Particle-1 a 1,048,576-token context and
943,718-token output ceiling, with no mandatory reasoning. These are provider
limits, not requested per-step output sizes.

The initial configured account snapshot reported 220 daily requests used and
720 crew requests remaining. That snapshot is not a throughput guarantee.
Live results will be recorded after execution.

## Initial live checkpoint

The suite controller is active, with progress updates scheduled every two
minutes in the current session (automation `aut_240ec6bde001JDoovzqLRxAHyh`). At
34 seconds, Labs `attention-sparse` had one 429 response and no completed
outline/body sections yet. Its unknown-usage receipt retains 21,814 tokens of
admission allowance, leaving 978,186. No case has finished and baseline has not
started. The bounded retry/pacing path is active; one busy response is not
evidence of a repeated failure pattern for Particle-1.

The isolated legacy `test_core.py` check completed 216 assertions but exited 1
after a Qt paint callback raised `KeyError: chart_out`. The current source now
maps the history channels `in`/`out` to the theme's `chart_input`/`chart_output`
keys. All **18 UI performance/rendering tests pass**. The font-coverage assertion
now uses Qt's Unicode codepoint overload (`supportsCharacter(ord(char))`); direct
glyph/cmap inspection confirms the bundled Vietnamese glyphs exist. The legacy
rerun completed with **216 checks passed**, exit 0. This display-only repair was made after v6 was frozen;
the v6 runtime is unchanged and its CLI generation does not use the usage-chart
widget.

At the 270-second checkpoint, Labs had completed its outline and one body
section, with two measured responses (10,770 tokens) and four 429 responses
retaining 102,482 tokens of unknown-usage allowance. Remaining admission
allowance was 886,748, with no pending receipt. Neither variant had recorded a
finished case. The existing controller remained active. This repeated provider
rate limiting is retained as a throughput concern for the replacement route;
generation failures, empty output and truncation have not yet been observed.

## First Labs case failure

Labs `attention-sparse` then failed after eight requests and 382.22 seconds at
the writer's model-step deadline. The response diagnostics retain five 429s,
two complete responses and one timeout; only one body section was saved. There
was no empty/truncated response and no token-cap failure. The measured subtotal
is 10,770 tokens, with six unknown-usage receipts retaining 162,010 tokens of
allowance, leaving 827,220. No receipt remains pending for this failed attempt.

The failure remains in the study. Single-pass `attention-sparse` also failed
after three 429 responses and 120.06 seconds. None of those responses supplied
usage; retained allowance is 91,530 tokens and total actual usage is unknown.
Both variants now have zero completed, one failed and nine unrecorded cases.
The original controller is active on the second pair, with single-pass
`attention-dense` first; its first response is another 429. The bounded stop
rules remain active; no replacement process or retry of a failed case was
launched.

Baseline `attention-dense` also failed after three requests and 180.30 seconds:
two 429 responses and one timeout. Its two cases therefore have zero completed
and two consecutive failures, six unknown-usage requests and 184,533 tokens of
retained allowance. Labs `attention-dense` is finishing the active pair; at 63
seconds its outline was saved, one 429 was recorded, measured usage was 4,959
tokens and one unknown-usage receipt retained 23,390 tokens of allowance. The
controller checks its failure guard between pairs, so it will stop after this
pair instead of starting a third pair. No empty/truncated response has been
recorded in either variant.

## Final blocked results

V6 stopped after the second pair at `2026-12-04T12:13:06Z`. Each variant has
**zero completed, two failed and eight unrun cases**. No generation runner,
controller lock or unsettled request receipt remains. All 100 frozen runtime
files and the runner hash verify; provenance checks passed for all four attempts.

| Variant | Case | Requests | Seconds | 429 | Timeout | Remaining admission |
|---|---|---:|---:|---:|---:|---:|
| Labs | attention-sparse | 8 | 382.22 | 5 | 1 | 827,220 |
| Single-pass | attention-sparse | 3 | 120.06 | 3 | 0 | 908,470 |
| Single-pass | attention-dense | 3 | 180.30 | 2 | 1 | 906,997 |
| Labs | attention-dense | 4 | 151.34 | 3 | 0 | 924,871 |

The 18 requests yielded 13 busy responses, two timeouts and three complete
step responses (two outlines and one Introduction), with no empty/truncated
response. Labs measured 15,729 tokens from three known receipts; nine
unknown-usage receipts retain 232,180 tokens of allowance. Baseline has no
measured receipt; its six unknown-usage receipts retain 184,533 tokens of
allowance. Total actual usage remains unknown for both variants. The known
baseline subtotal of zero does not establish zero consumption.

None of these failures exhausted the 1M token cap. The final configured account
query succeeded with 224 daily requests used and 716 crew requests remaining,
so the daily account quota was not exhausted. The observed blocker is repeated
429s and response deadlines on the configured Particle route; the retained
evidence does not establish which upstream provider component caused it or
generalize to every model. No extra inference was sent to diagnose this.

Final analysis: `analysis-final-partial/REPORT.md` and `analysis.json`.
Comparison verification: `comparison/comparison.json`, with two incomplete
pairs and eight pending pairs. There are **no ready A/B manuscripts and no
review decisions**, so no blinded draft packet or quality/win-rate result exists.
No partial draft was promoted into a completed benchmark output.

Four selected checks of the retained Introduction are saved under
`inspection/partial-draft-source-checks.json`: selected numerical/theoretical
claims match the supplied abstracts, while a claim about absent matched
measurements should explicitly be limited to those supplied excerpts. This
is a source check of one unfinished section, not an article-quality assessment.

Further v6 calls are stopped under the configured failure guard. The production
ERNIE exclusion remains in place. V3-v5 raw outputs/protocols and v6 frozen
runtime/results remain preserved. Verification completed: 203 focused tests,
18 subtests, 18 UI tests and the isolated legacy script's 216 checks passed.
The v6 progress automation `aut_240ec6bde001JDoovzqLRxAHyh` was deleted after
the blocked result was reported; no periodic v6 prompts remain scheduled.

## Later diagnosis requested by the user

At 14:46 UTC, a bounded replay of the exact failed dense-case body request
returned an original HTTP 429 with `provider_name = Particle AI` and
`limit_source = upstream_provider_shared_pool`. Short application calls to
Particle and Super VL both succeeded. The account query still had 776 daily
free requests remaining. See `docs/2026-12-04-model-call-diagnosis.md` for
sanitized evidence and the production error-logging repair. These separate
probes do not change v6 results or recover the discarded metadata of historical
errors; the original 100-file snapshot is preserved.
