# Writing evidence and article quality changes

The verified MT-Bench run produced correct measurements but its article had malformed author metadata, raw dictionary output, unsupported named studies, incomplete result context and a sampled claim audit. This change implements the first four proposed improvements.

## Behavior

- Bibliographic metadata is normalized at ingestion, resume and rendering. A string author field becomes one preserved name rather than individual characters. Invalid names, years, date formats and required URLs are rejected before inference. Source text and explicit arXiv versions remain intact.
- Every quality-writing request and scoped revision receives complete measured facts, controls, reference metadata and separate verification status. Those facts are not passed through excerpt selection. A model that cannot fit the required context is skipped. Execution and frozen-input integrity are distinguished from an independent recalculation and unknown original data-collection conditions.
- Independent verification is bound to the current code, result file and immutable input manifest; stale records cannot imply verification. Per-cell recorded evidence gives the reviewer addressable sources for local measurements.
- Named author/year studies must resolve to registered references before a writing section can complete. The final source audit assigns every detected cited study and quantitative prose claim, including short numerical statements, in batches of eight. Completed batches are bound to the article, sources, references and assignment for safe reuse.
- Results tables are generated from measured data, including all eight agreement cells, exclusions, retention, question coverage and percentile bootstrap intervals. Full-precision metrics and diagnostics remain in the machine-readable artifacts.
- Revised drafts receive a fresh audit even when some revision requests have no usable section scope. Those unresolved requests remain open and cannot be erased by a high reviewer score.

## Retrying and evidence preservation

The harness accepts `--retry-from writer`. It archives superseded article/review artifacts and caches while retaining experiment code, measurements, conformance approval, execution records, figures and independent numerical verification. Valid report-only resumes do not probe WSL and disable new execution.

The live writer replay retained eleven predecessor nodes and all original measurements. The previous article is preserved under `context/retries/20261107T135348049719Z-7b651e91/` in the study run. The first expanded audit covered 98 claims; it triggered a scoped revision rather than implying that an accepted quotation proves every interpretation. A subsequent audit checks the revised article.

## Validation

Regression coverage includes metadata normalization and rejection, complete result packets under constrained context, current/stale verification bindings, formatted nested tables, unsupported named studies, short quantitative claims, audits larger than 24 claims, cache invalidation, partial audits, report-only retries, immutable experiment artifacts, draft resume and unresolved revision scope.

The legacy Retry UI fixture now waits for the assistant message to be committed instead of assuming a fixed 600 ms delay. This changes the test synchronization, not application behavior.

Validation results: 142 targeted writing/evidence/resume/review tests passed, followed by 24 focused retry/evidence tests. The full suite passed 391 tests and 18 subtests, with its legacy regression initially failing on UI synchronization. After correcting that fixture to wait for finite chat rendering as well as worker completion, the legacy regression passed separately in 119.53 seconds. All 392 test cases have therefore passed on the final production code. Compilation and git diff whitespace checks passed.

The report-only rewrite used 49 model requests; a subsequent review-only run used 27 requests with new execution disabled. The final audit assessed all 92 detected required claims and is bound to the current report hash, with no unresolved reference-registry entries. It records 51 source-support findings and unresolved revision scope. The internal article score is 68/100 and readiness remains needs_review. Those model assessments are fallible and are not an acceptance probability.

Post-implementation validation confirms that the experiment code and measurement file match their independently verified hashes, the figure matches the original experiment artifact, and all eight measured cells remain present. These checks are saved in the run's context/implementation_validation.json.

The article remains an aided archived-data replication. These checks do not establish novelty, independently authenticate the original annotation process, or certify publication readiness.
