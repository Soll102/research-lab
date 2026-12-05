# Model-call diagnosis after the blocked Particle study

The replayed failure is an **upstream shared-pool rate limit at Particle AI**.
OpenRouter's actual HTTP 429 response supplies
`error.metadata.limit_source = upstream_provider_shared_pool` and
`provider_name = Particle AI`. It also reports `is_byok = false` and
`Retry-After: 1`. The upstream message says that the free Particle endpoint is
temporarily rate-limited upstream.

This conclusion is bound to the reproduced request. V6's old error handler
discarded the original 429 details, so the precise originating layer of every
historical 429 or timeout cannot be reconstructed from those logs alone.

## Controlled diagnostic calls

Three inference requests were made at 14:46 UTC on December 4, using the same
saved application credential, fixed HTTPS OpenRouter endpoint, zero-price
provider filter and production `services.chat_complete` transport. Each probe
had a one-request ledger cap, no automatic empty-response retry, and a
45-second absolute deadline. They ran outside the frozen benchmark. No model
exclusion, account setting, endpoint or routing policy was relaxed.

| Call | Input | Result | Duration | Measured tokens | Cost |
|---|---|---|---:|---:|---:|
| Particle-1 | Reply OK | HTTP 200, provider Particle AI | 9.00 s | 66 | 0 |
| Super VL | Reply OK | HTTP 200, provider Nvidia | 1.91 s | 25 | 0 |
| Particle-1 | Exact failed v6 body-section request | HTTP 429, upstream_provider_shared_pool | 10.31 s | Unknown | Unknown |

The exact replay used 18,844 prompt characters and `max_tokens = 1,784`, with
the same message sequence and generation fields as
`v6/labs/cases/attention-dense/context/request-0002-0.json`. The saved request
SHA-256 is `ace14582a25ee2e28a0d6092ceb399b52f462844aec5093608de8da6b7e3e9d7`.
The request fits the catalog's context/output ceilings; the response is a rate
limit rather than an invalid-context/parameter error. These three observations
do not isolate prompt size as the cause: transient availability and provider
token/request quotas are not controlled by this probe sequence.

The account query at the start returned 224/1,000 daily free requests used,
776 remaining (716 available to Labs after its 60-request chat reserve).
No environment HTTP proxy or custom CA override was configured. The successful
calls establish current authentication, routing and JSON generation capability;
they do not establish that long writing or an entire benchmark will finish.

Sanitized evidence and the reproducible bounded probe are retained under
`tmp/model-call-diagnostics-20261204/`:

- `particle-app.json`: SHA-256 `cd667132b427a54441cacc309724f9dc53837fd0ede3ae0869b4a7459a031e39`
- `supervl-app.json`: SHA-256 `7f056f5e57410c52a4d3820ac8cf5265c79039c91175840f722336e97e3b531e`
- `particle-replay-dense.json`: SHA-256 `716f6c2423a9598200b179a77bd6ec0e94529271f646c2a1abd9ad18952f9a4b`
- `quota-before.json`: SHA-256 `b5e9cc03b7ac91efe41c9be558d1c52324f33de121fccfadc27b7aa068e40ab6`

## Application defects found and repaired

The old `_http_error(429, ...)` ignored the actual body and always asserted that
the provider was out of quota, including an obsolete model suggestion. This
hid whether the limiting layer was the user's daily account allowance,
OpenRouter's request rate, or an upstream shared pool. Non-200 response logs
also lacked the original error message and routing metadata.

The repaired transport preserves bounded, credential-redacted error facts:
HTTP status separately from the embedded error code, original message, provider,
error type, provider code, limit source, request ID, rate-limit headers and
retry delay. Only declared scalar fields are retained; raw metadata, upstream
bodies, authorization headers and arbitrary extra fields are excluded. The Crew
response receipt now stores this diagnostic. The rate-limit message explicitly
identifies an upstream shared free pool when OpenRouter supplies that source,
and no longer invents a daily-quota explanation for an unknown 429.

The inspection also found that a choice-level error inside HTTP 200 could
previously return partial content as success. The complete-response path now
raises for either a top-level or choice-level error and retains any measured
usage. HTTP 429s without usage still retain their admission reservations.

Verification passed **96 tests and 18 subtests**, covering the retained shared-pool
response shape, gateway headers, header casing, redaction/bounds, choice-level
errors, saved Crew receipts, deadlines, retry limits, accounting and quota.
The sanitized live 429 evidence also replays offline through the repaired handler
with the correct provider, limit source and one-second retry hint. Compilation
and `git diff --check` pass; all 100 v6 runtime hashes still match. Only the three
diagnostic inference requests in the table were sent.

## Consequences for continuation

The 1M cap is a local per-case admission allowance; it is not sent as an
individual request's `max_tokens`. Increasing it cannot increase Particle's
upstream shared-pool capacity. Bounded retries and pacing can recover transient
limits, but their waits consume the existing model-step deadline; a retry
sequence can therefore end in a local step timeout while token allowance
remains. The diagnostic replay does not identify the cause of every old timeout.

The frozen v6 remains blocked with its original outputs and runtime unchanged.
The current production logging fix needs a new snapshot for any subsequent
controlled benchmark. A short successful probe alone is insufficient to resume
all ten writing pairs. Changing model/provider would be a new matched study;
it would not repair or overwrite v6. The existing ERNIE exclusion is retained.

References: [OpenRouter limits](https://openrouter.ai/docs/api/reference/limits)
and [error response format](https://openrouter.ai/docs/api/reference/errors-and-debugging).
