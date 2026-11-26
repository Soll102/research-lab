# Release 5: Labs quality workspace and material-based evaluation

Status: approved functional design; OpenRouter free models only. Parent:
[Labs expansion](2026-11-19-labs-expansion-design.md).
This specifies features and data/state contracts, not a new visual theme.

## App boundary

The existing `BenchmarksPage` displays Artificial Analysis model intelligence
rankings. Preserve it unchanged; those scores do not measure Labs manuscript
quality. Add research-quality controls inside Labs using existing fonts/colors,
workspace selection, workers, progress and export patterns. No web-app rewrite,
new model leaderboard or decorative universal readiness score.

Read committed run/result/validation manifests through a bounded, read-only data
adapter, not direct UI parsing of arbitrary worker logs. Extend the workspace's
mode/import controls from Release 2 with review, comparison and engine setup.
Run model/container/compile tasks in cancellable workers, never the Qt UI thread.

## Researcher actions

- Inspect typed materials and numeric/condition findings; revisit consent or
  observation approvals without editing frozen artifacts in-place.
- Select Labs or an available external engine, with dependency/permission/model
  capability diagnostics. Engine selection does not install or launch anything.
- Inspect readiness by material, measurements, manuscript, venue and human review;
  open exact affected source/observation locations and honest audit scope.
- Compare saved immutable runs with their source maps, cost, failures and declared
  comparability. A descriptive comparison must not look like a controlled win.
- Review A/B packets and save A/tie/B decisions and notes bound to both documents,
  reviewer identity/time and packet hashes. Duplicate/edited decisions are
  versioned with prior records, not silently overwritten.
- Export manuscript and separate evidence/review packages; show unresolved venue
  policy and scientific findings before packaging.

Empty, loading, interrupted, error, stale, unjudged and permission-denied states
are explicit. Missing external dependencies disable only the external action.
Reviewer identities/private mappings are excluded from blinded review exports.
Accessible labels, keyboard navigation and resizable panels remain required.

## Material-based evaluation suite

Keep LabsPaperBench v1 intact. Add `LabsResearchBench` schema 1 alongside it,
using common Release 1 manifest/comparison helpers and Release 2 import/validation
contracts. Initial development fixtures comprise six project families, each with
valid and adversarial inputs; they are not six independent research domains or
a statistically powered performance dataset.

Families: latency/memory tradeoffs; accuracy count ratios; retrieval quality;
negative/failed experiments; repeated-trial uncertainty; and multilingual idea
notes with English paper output. Adversarial versions include mixed units,
wrong denominator, mismatched source attribution, omitted failures, duplicate
trials, absent hardware, stale/unbound figures and changed input hashes.

Synthetic numerical fixtures are visibly synthetic software tests. Separately
curated source snippets/full-text excerpts record authenticity, URL, license,
date, content hash and scope. No fabricated bibliographic source is presented as
published evidence. Original logs and gold receipts are kept in separate roots;
gold never enters writer, broker or judge material selection.

Tracks: `ingestion`, `results-validation`, `writing`, `pipeline`, `recovery`,
`conference-export`. Add separately opt-in `live-discovery`; it is not mixed
into frozen-source drafting comparisons. Each reports its own eligible/failed/
missing denominator, not one averaged quality score.

## Experimental protocol

Production engines: native Labs sections, native Labs single-pass ablation,
adapted PaperOrchestra. Every writing, reflection and judging model is an exact
validated OpenRouter `:free` ID. No native upstream provider mode is offered.
Freeze materials, model/settings, available source text, venue, code/environment,
budgets and rubric. Record actual conditions and use strict/descriptive mode as
specified in Release 1/4. Do not infer budget equivalence from equal target words.

Support repeat IDs and a cost-matched condition, but do not launch repetitions
automatically from an offline command. Keep failed runs and partial reviews in
coverage. Analyze at project-family level rather than treating detail variants
or retries as additional independent projects. Scores remain descriptive until
enough independently curated projects and human judgments exist.

Define the initial resource condition as `equal_production_token_budget`:
100,000 total production tokens per project/variant, 80 requests, a 90-second
model-step limit and a 15-minute production deadline. These proposed defaults
are configurable, frozen in each experiment manifest, and do not alter ordinary
app-budget settings. Count discovery, writer/internal review, refinement and
every failed retry; independent grading/calibration is reported separately.
Normalize provider token usage without double-counting reasoning tokens already
included in completion totals. Missing/ambiguous usage is unknown, not zero.

Reserve bounded prompt/output capacity before a provider call; refuse a call
whose allowance cannot fit the remaining budget. Stop at the first exhausted
request/token/deadline bound; incomplete outputs remain incomplete. If actual
provider usage violates a bound despite reservation, record over-budget status
and do not certify the resource condition. No hidden reruns or token padding
may be used to force matched consumption.

`actual_token_matched` additionally requires valid complete usage for both runs
and `abs(tokens_A - tokens_B) / max(tokens_A, tokens_B) <= 0.05`, with a positive
denominator. Runs sharing a cap but exceeding that difference are equal-budget
studies, not actual cost-matched studies. Monetary spend is separately recorded
when available and null otherwise; free models do not imply zero computational
effort or equal resources.

Quality dimensions are grounding, coverage, synthesis, comparability, clarity
and limitations, plus deterministic number/condition/figure fidelity. Calibrate
the model judge on held-out gross and subtle controls. Human reviewers receive
counterbalanced packets with approved materials and the correct per-draft source
maps; display disagreement and unreviewed counts. No model preference is
converted into a human decision or publication acceptance estimate.

## Acceptance

Tests cover external rankings versus research-quality labels, disabled/unavailable
engines, zero-result/unjudged/stale states, exact finding navigation, protected
review histories, A/B privacy, worker cancellation, malformed manifests, package
boundaries, keyboard access and responsive desktop panel sizing. Use fake engines
and no model/network requests in UI CI.

All valid ingestion fixtures must preserve exact selected values/bindings; every
specified deterministic corruption fixture must trigger its expected issue.
Do not require a live LLM to detect every semantic error in order for offline
tests to pass. Document remaining detection gaps and collect real judgments
before making scientific/editorial performance claims.

The first shipped dashboard is an honest research review workbench, not evidence
that the underlying science or the new framework has been independently validated.
