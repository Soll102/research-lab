# Release 4: optional PaperOrchestra integration

Status: approved; OpenRouter free models only. Parent:
[Labs expansion](2026-11-19-labs-expansion-design.md).
User request: add PaperOrchestra alongside incremental Labs expansion, not a
replacement for the native engine.

## Upstream evidence and pin

Initial upstream reference:
`https://github.com/google-research/paper-orchestra` at
`d9bae997e793a015ed38bb1605be9eb58c00284f`.
The adapter/install manifest records commit, license, dependency-lock hash and
all local adaptation hashes. Updating that pin is a separate review/action.

The pinned writer consumes an idea file, experiment-log file, figures, conference
guidelines/template and source discovery. Its LLM utility selects Gemini/OpenAI
by model-name heuristics, and its OpenAI client does not configure OpenRouter.
The CLI does not turn the writer's Boolean failure into reliable exit status.
Retry helpers remove/recreate their own output directories. PDF generation and
upstream plotting/refinement are not Labs' sandbox or accounting contracts.
These differences are integration requirements, not proof of matching behavior.

## Engine modes

`paper_orchestra_adapted` is the only supported external engine: preserve upstream
outline/literature/section/refinement algorithms, but replace model, retrieval,
compile and executable-plot boundaries through versioned hooks. Model requests
route through Labs' bounded OpenRouter transport. Label the engine adapted in
all manifests/UI/results; never call it an unmodified upstream baseline.
An additional declared adaptation supplies stable canonical-results table
placeholders and deterministic insertion/preservation after section generation
and every refinement boundary. It does not accept a model rewrite of an approved
table as the canonical result. Generated numeric prose/captions are still audited.

Direct upstream Gemini/OpenAI execution and `paper_orchestra_native` are outside
the approved scope. Reject such engine/provider settings in CLI, UI and job
validation. No provider-key configuration UI is added. All writing, internal
reflection, extraction and independent judging use validated OpenRouter `:free`
models; unavailable free vision/context capability blocks the requested job
rather than selecting a paid model or skipping a required stage.

The first external release supports `paper_from_existing_results`, existing safe
figures, and no arbitrary generated plotting code. Labs stays the default; failed
external runs retain partial artifacts and offer an explicit fresh Labs attempt,
never an automatic undocumented fallback.

## Isolation and installation

External dependencies are not imported into the PySide6 process or default app
requirements. Provide an explicit setup action that builds/installs a locked
Docker worker, records image digest/upstream pin, and runs an offline diagnostic.
No dependency installation or image pull on app startup, engine selection or
benchmark validation. Windows users without Docker still have fully working Labs.

Worker execution requires explicit external-engine consent, a prepared image and
finite request/token/time limits. Do not reuse the existing experiment checkbox
as permission to install/run upstream code. Display that external TeX/refinement
execution is involved even when new scientific experiments are disabled.

Each job gets read-only selected snapshots and templates, a fresh writable output
mount, bounded temporary storage, non-root UID, dropped capabilities, restricted
network, no host Docker socket, no host home/workspace mount and no ambient keys.
Upstream cleanup can affect only that fresh job output. Cancel/timeout stops the
worker process/container and retains partial outputs without scoring completion.

## Adapted transport and frozen discovery

Use an authenticated per-job broker over parent-owned stdin/stdout JSONL pipes;
the worker has no network access. The host retains OpenRouter credentials. Requests carry job/role,
messages, declared model and output budget; responses carry text plus actual
usage and errors. Bind a temporary job capability, never a persistent API key.
Before every provider call, the host checks allowed model, job cancellation,
deadline, request allowance and input/output token capacity. Retries are charged
as requests; global app quota applies. Do not reset limits through worker retries.
The broker revalidates every exact model ID using Release 1's shared free-model
policy, including retries and fallbacks. The worker cannot choose an endpoint or
pass a `models` array/provider credential. Zero-price provider caps are applied
by the host transport. Correlated pipe replies support concurrent source agents
without exposing an HTTP listener or direct provider egress.

Image/PDF-dependent upstream review either uses an approved compatible multimodal
model through the broker or reports an unsupported capability before starting.
Do not rename a free model to trick upstream routing heuristics or silently omit
an evaluation stage. Record every role's actual model and fallback, if enabled.

Adapted benchmark mode replaces all retrieval/full-text calls with the frozen
benchmark source service. Pass citation identities and available text, not gold
mandatory-reference labels, expected measurements or judge decisions. Network
access cannot bypass frozen retrieval. For normal app runs, bounded retrieved
sources come from the host source adapters with their scope and errors retained.

## Common request/result contract

The host constructs a versioned job request from approved project inputs: schema,
job ID, engine/pin, project-mode/hash, selected snapshots, registry/approval hash,
source policy/registry, venue profile, provider/model configuration references,
sharing permissions and finite budgets. Secrets are not persisted in this object.

Stage only the selected, consented materials. Generate the upstream idea/log
inputs deterministically from approved notes and observations, preserving failed/
negative results and provenance; preserve raw selected inputs separately.
Bind every generated input to original snapshot/registry hashes. Never stage
the original manuscript or evaluator gold merely because an upstream batch
example expects an `original_paper.pdf`; use the single-paper integration path.

Normalize output as an engine-owned artifact manifest: document kind/path/hash,
TeX/BibTeX/PDF/figure paths and hashes, source/citation map, stages completed,
usage completeness, execution status and unresolved adapter/audit issues.
Allowed states are `complete | interrupted | failed | unavailable`.
Validate upstream return value, fresh required outputs and compiler findings;
exit code 0 or an existing PDF alone is not completion.

External TeX stays TeX. Optional extracted text is a review aid with its own hash
and scope; it is not represented as an exact native Markdown manuscript or a
completed Labs DAG. Shared evidence review uses source/observation anchors and
format-specific span extractors, with unsupported macros/coverage explicit.
Unknown audit coverage keeps `quality.manuscript: needs_review`.

## Free-only evaluation

Never pass a host `.env` or mount credential files into a worker. Use a keyless
worker with a scoped broker capability; inherited Gemini/OpenAI/Vertex credential
variables are excluded. Legacy/native-provider job settings are rejected, not
translated into paid model calls. Keep upstream provider utilities disconnected
from all execution paths through the explicitly versioned adapter hooks.

Release 1 comparison packets accept normalized external artifacts in descriptive
mode. Strict cross-engine comparability additionally requires identical approved
material bytes, frozen source identities/text, venue, actual model/settings and
review protocol; engine/adaptation differences are the declared treatment.
Calling that a matched-engine study does not assert upstream dataset equivalence.

Offline tests use fake worker, broker, retrieval and compiler/provider adapters.
Cover absent Docker/image, unsupported models, consent denial, bounded staging,
credential/gold exclusion, malicious cleanup paths, output traversal/symlinks,
false CLI success, stale PDFs, denied direct-provider/paid-model requests, retries and
quota exhaustion, cancellation, TeX audit gaps and preserved engine identity.

An explicitly authorized small live smoke job can demonstrate actual integration
only after offline tests and isolation diagnostics pass. Live quality claims
require the separately planned material suite and independent review.

## Matched-engine comparison profile

`matched_engine_study` is distinct from `controlled_ablation`. Required matching
conditions are selected material bytes and approval/sharing scope, source
identities/text/scope, venue profile/style bytes, actual writer and internal
review model/settings/capabilities, independent rubric/judge protocol, resource
condition and manuscript-review representation. Treat differences in engine
algorithms, declared integration hooks, installed engine dependency environments
and their pinned revisions as the explicit treatment, not hidden mismatches.
Shared host orchestration/scoring code and environment must be pinned and equal.

Report `matched_engine_study_verified`,
`controlled_ablation_verified`, `actual_token_matched` and every mismatch
separately. A matched engine study is not a controlled Labs drafting ablation,
and live retrieval prevents source matching unless actual
retrieved evidence is demonstrably identical. Missing usage or unsupported
sampling settings prevent matching; they cannot be replaced with estimates.

For this profile, both engines must supply freshly compiled `A.pdf`/`B.pdf` in
the same pinned venue format. Human reviewers read those PDFs with their
per-draft source/material evidence. Model reviewers receive `A.review.txt`/
`B.review.txt` extracted from those PDFs using the same extractor/version,
with paragraph/page locations, PDF/text hashes and extraction/visual coverage
limitations. Optional original Markdown/TeX remains exact, separately named
source material, not the review-text identity. Unsafe/unavailable compilation
or failed extraction blocks the verified matched profile; descriptive/source
review is still explicitly available with its limitations.

## Minimum desktop deliverable

Release 4 includes additive controls for external setup/diagnostics, engine
selection, sharing/execution consent, progress/cancellation and opening the
result/reference-draft artifacts. Installation, broker and worker jobs run off
the UI thread. These controls work without Release 5's comparison/review
workbench, which expands them rather than supplying the first usable UI.
