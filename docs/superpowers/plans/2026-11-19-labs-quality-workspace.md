# Labs Quality Workspace Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose honest research-quality review and evaluate native/adapted engines on material-based, failure-aware development fixtures.

**Architecture:** Read versioned run/engine/validation contracts through a bounded adapter and display them inside Labs, separate from external model rankings. Reuse prior release import, broker, document and comparison contracts for a new LabsResearchBench suite. Keep software/numeric fidelity, model judgment, human preference and resource use as separate dimensions.

**Tech Stack:** Python 3.11+, PySide6 model/view widgets and QThread workers, pytest, standard-library JSON/hashlib/statistics; existing OpenRouter free-only transport and optional isolated writer runtime.

**Spec:** [Release 5](../specs/2026-11-19-labs-quality-workspace-design.md), [approved parent](../specs/2026-11-19-labs-expansion-design.md).

## Global Constraints

- Python 3.11 or newer; PySide6 desktop; Windows is the primary platform.
- Only OpenRouter `:free` models in the app's validated free catalog may be called, including every fallback and judge.
- No direct Gemini/OpenAI provider mode, paid model fallback or model-suffix rewriting.
- Offline validation sends no model requests, installs no dependencies and executes no supplied code.
- Preserve frozen v1 benchmark inputs and all historical attempts and human decisions.
- Human approvals are attributable records bound to exact artifacts; models cannot grant them.
- Never serialize credentials in project files, checkpoints, manifests, prompts or exported packages.
- UI changes are additive, retain existing styling/components, and do not rebuild unrelated pages.
- Resource condition: 100,000 production tokens, 80 requests, 90-second model steps, 15-minute project/variant deadline; grading/calibration counted separately.
- `actual_token_matched` requires complete positive totals with `abs(A-B)/max(A,B) <= 0.05`; equal caps alone are not matched consumption. Money is null when unreported.
- Execute after Releases 1–4, preserving their approved current-working-snapshot/worktree baseline. No live evaluation or installation is implied by plan approval.

## Review Focus

- Artificial Analysis rankings must never be presented as Labs manuscript performance — Tasks 1 and 5.
- Malformed/stale manifests or missing judgments must not display zero scores or verified readiness — Task 1.
- Gold receipts, reviewer identities and engine mappings must never enter writer/broker or blinded packet inputs — Tasks 2 and 4.
- Retries/detail variants must not inflate independent project counts or erase failures — Tasks 3 and 6.
- UI cancellation, revoked sharing and missing Docker must leave usable native Labs and inspectable partial output — Task 5.

---

## File structure

New tests explicitly import pytest, `sys`, `Path` and used JSON helpers, and prepend `Path(__file__).resolve().parents[1]` to `sys.path` before app imports. UI tests create a local offscreen `qapp` fixture (`QApplication.instance() or QApplication([])`), with no ambient application/key dependency.

- `core/research_quality_data.py`: bounded read-only quality/document/finding adapter.
- `core/research_reviews.py`: immutable hash-bound human review history and private/public packet handling.
- `core/research_quality_ui.py`: research review workbench using existing Lato/Slate native widgets.
- `benchmarks/research/benchmark.py`: LabsResearchBench validation/ingestion/results/writing/pipeline/recovery/export CLI.
- `benchmarks/research/data/cases.json`, `corpus.json`, `production/<family>/*`, `sources/methods_excerpt.txt`, `sources/limitations_excerpt.txt`, `sources/licenses.json`, `gold/<case>.json`: explicitly separated synthetic observations, authentic source text/license evidence and evaluation-only receipts.
- `benchmarks/research/report.py`: family-level coverage/fidelity/judgment/resource summaries without invented quality rankings.
- Existing Labs setup/workers, benchmark comparison/provenance, native/adapted engine contracts: narrow reuse, not a second transport/orchestrator.

### Task 1: Normalize bounded quality records and exact finding navigation

**Files:** Create `python-app/core/research_quality_data.py`, `python-app/tests/test_research_quality_data.py`.

**Interfaces:** Produce `read_quality(run: Path) -> dict`, `finding_target(run: Path, finding: dict) -> dict`, `read_comparison(path: Path) -> dict`. Return `{schema,engine,mode,quality,coverage,usage,document,findings,errors}`. Read only allowlisted result/readiness/inventory/validation/engine manifests; 2 MiB per JSON document, known safe relative paths and no symlinks. Legacy fields map conservatively to existing states; absent quality/judgment remains unknown/null.

- [x] **Step 1: Write stale/malformed/missing-score and source-location tests.** Use prior release saved/native/adapted fixture records; no direct parsing of worker prompt/log files.

```python
def test_missing_judgment_is_not_a_zero_quality_score(tmp_path):
    from core.research_quality_data import read_quality
    (tmp_path/"run.json").write_text('{"status":"needs_review","has_report":true}', encoding="utf8")
    record = read_quality(tmp_path)
    assert record["coverage"]["independent_quality"] is None
    assert record["quality"]["manuscript"] == "needs_review"
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_quality_data.py -q`.** Expected FAIL: missing data adapter.
- [x] **Step 3: Implement the three read-only functions.** Validate versions/hashes, bounds and contained paths before reading; avoid raw prompt/private-log ingestion. Findings navigate to exact approved observation/source locations, or show unresolved location explicitly. Completion, validation, review and venue are distinct; no composite publication-readiness score is inferred.
- [x] **Step 4: Run the Task 1 test command again.** Expected all PASS for external TeX, absent Markdown, stale PDF/registry, oversized JSON, linked targets and malformed comparison manifests.
- [ ] **Step 5: Commit Task 1 files:** `git add python-app/core/research_quality_data.py python-app/tests/test_research_quality_data.py`, then `git commit -m "feat: normalize bounded research quality records"`.

### Task 2: Add a separated material-based development suite

**Files:** Create `python-app/benchmarks/research/benchmark.py`, `data/cases.json`, `data/corpus.json`, `data/production/`, `data/sources/methods_excerpt.txt`, `data/sources/limitations_excerpt.txt`, `data/sources/licenses.json`, `data/gold/`, `README.md`, `python-app/tests/test_research_benchmark_data.py`.

**Interfaces:** Produce `load_dataset(data: Path) -> tuple[dict, dict, dict]` and `production_input(case: dict, data: Path) -> dict`. `cases.json` schema 1 identifies six families, each with valid/adversarial cases (12 total), project family IDs, input files and track eligibility; gold stays separate. `production_input` is an allowlist projection without gold/expected results. Retain exact authentic existing abstract snapshots and add two genuinely licensed full-text excerpts: one methods passage and one limitations passage. Store the passages in the named files with real source identities/URLs/dates/hash/license proof in corpus/licenses records; never label abstract content as full text.

- [x] **Step 1: Write corpus/fixture/schema/gold-isolation tests.** Families are latency/memory, accuracy counts, retrieval, negative/failed trials, repetition/uncertainty, multilingual notes/English output. Use exact synthetic data such as 8 agreeing out of 10 eligible (80%) and adversarial 90%, mixed s/ms, duplicate seeds, missing hardware, omitted failures and stale figures. Require the two source excerpts to have declared `licensed_fulltext_excerpt` scope, authentic licensed metadata and matching content hashes; include a full-text-only limitation probe in evaluation gold. Preserve v1 dataset bytes.

```python
def test_production_case_projection_never_includes_gold():
    from benchmarks.research.benchmark import production_input
    case = {"id":"accuracy-valid","family":"accuracy","question":"Report recorded accuracy",
        "materials":["production/accuracy/results.csv"], "gold":"gold/accuracy-valid.json"}
    view = production_input(case, Path("python-app/benchmarks/research/data"))
    assert "gold" not in json.dumps(view)
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_benchmark_data.py -q`.** Expected FAIL: missing suite/projection.
- [x] **Step 3: Implement versioned fixtures and validation CLI.** Curate the two short methods/limitations passages from real published sources with verified redistribution permission (for example, a source explicitly licensed CC BY); the builder selects actual relevant sources and records license evidence, not invented paper metadata or a guessed license. Unverified license/content blocks these fixtures rather than silently substituting abstracts. `validate` subsequently reads/hashes offline only, with no SDK/model refresh/runtime installation. Label numeric data synthetic and preserve authentic source metadata. Keep location gold/probe answers/corruption codes only in evaluator roots; validate every input/mapping/grant before running.
- [x] **Step 4: Run `python -m pytest python-app/tests/test_research_benchmark_data.py -q` and `python python-app/benchmarks/research/benchmark.py validate`.** Expected PASS, 12 cases/6 families, two licensed full-text source passages with correct scopes/hashes, and unchanged LabsPaperBench v1 hashes. A broader expert-curated corpus remains separate research work, not a passing-fixture prerequisite.
- [ ] **Step 5: Commit Task 2 files:** `git add python-app/benchmarks/research python-app/tests/test_research_benchmark_data.py`, then `git commit -m "feat: add separated research-material benchmark fixtures"`.

### Task 3: Exercise real production interfaces with explicit live/repeat budgets

**Files:** Modify `python-app/benchmarks/research/benchmark.py`, `python-app/benchmarks/labs/benchmark.py:evidence_bank/judge_result`; create `python-app/tests/test_research_benchmark_pipeline.py`; reuse Release 1 provenance/budget and Release 4 `run_engine`.

**Interfaces:** Produce `run_case(case: dict, data: Path, output: Path, *, track: str, engine: str, variant: str, repeat_id: int, limits: dict, model: str, judge_model: str | None, live: bool = False) -> dict`. Tracks are `ingestion|results-validation|writing|pipeline|recovery|conference-export`; `live-discovery` is separate and opt-in. Engine is `labs|paper_orchestra_adapted`; native variants `labs|single-pass` share exact inputs/config. All scored rows bind case/family/repeat/attempt and actual conditions.

- [x] **Step 1: Write no-live-default and real-interface accounting tests.** Patch provider/worker adapters only; exercise actual import/validation, Crew or engine dispatcher and normalized statuses. Invalid fixtures can be correctly detected without pretending a manuscript completed; track-specific software fidelity is separate from production completion.
  Add source-bank tests: licensed extended-text quotes must bind `field:extended`, source hash and declared scope; a claim available only there cannot be certified from an abstract-only quote. Missing full-text evidence remains unresolved, not reconstructed from pretraining.

```python
def test_writing_requires_explicit_live_authorization(tmp_path):
    from benchmarks.research.benchmark import run_case
    with pytest.raises(ValueError, match="live"):
        run_case({"id":"accuracy-valid","family":"accuracy"}, Path("data"), tmp_path,
            track="writing", engine="labs", variant="labs", repeat_id=1,
            limits={"tokens":100000,"requests":80,"step_seconds":90,"seconds":900},
            model="nvidia/nemotron-3.5-super-vl:free", judge_model=None, live=False)
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_benchmark_pipeline.py -q`.** Expected FAIL: missing runner/live gate.
- [x] **Step 3: Implement pure ingestion/results tracks and live-gated production tracks.** Reject unauthorized production tracks before key access or any job setup; offline dataset validation remains separately available. Reuse approved synthetic-project import/grant fixtures, actual `Crew.run`/single-pass writer and adapted dispatcher; do not construct a mock manuscript scorer as the implementation. Copy only production projections/frozen sources into run/worker input, never gold. Keep reviewer calibration/usage separate and free-only. No implicit repetitions, setup or cross-engine fallback.
- [x] **Step 4: Implement frozen resume/repeat/status contracts.** Same generation/environment identity is required for resume; each attempt/repeat is immutable and failures remain in coverage. Persist resource caps and full/unknown actual usage, including discovery/internal review/revisions/retries, not independent grading. Recovery exercises stopped and invalidated checkpoints through production APIs with current permission/grants.
- [x] **Step 5: Extend source-bank/validation scope.** Extend `evidence_bank(report: str, sources: dict) -> dict` and rubric-3 `judge_result` in the shared benchmark with addressable `abstract|extended` field/scope/hash anchors. Offer extended quotes only when corresponding frozen text is supplied and its declared scope permits them; preserve old abstract-only behavior. Material findings still use approved shared observation anchors.
- [x] **Step 6: Run `python -m pytest python-app/tests/test_research_benchmark_pipeline.py python-app/tests/test_existing_results_pipeline.py python-app/tests/test_orchestra_broker.py python-app/tests/test_benchmark_judge_contract.py -q`.** Expected all PASS for gold exclusion, source-scope validation, free-model rejection, real ledger callbacks, stopped attempts and source/hash changes without live requests.
- [ ] **Step 7: Commit Task 3 files:** `git add python-app/benchmarks/research/benchmark.py python-app/benchmarks/labs/benchmark.py python-app/tests/test_research_benchmark_pipeline.py`, then `git commit -m "feat: evaluate native and adapted research pipelines with explicit budgets"`.

### Task 4: Store attributable human decisions and safe review packets

**Files:** Create `python-app/core/research_reviews.py`, `python-app/tests/test_research_reviews.py`; extend `python-app/benchmarks/labs/comparison.py` and ResearchBench review command.

**Interfaces:** Produce `append_decision(store: Path, packet: Path, case_id: str, decision: str, *, reviewer: str, notes: str, decided_at: str) -> dict`, `review_history(store: Path, case_id: str) -> list[dict]`, `export_review(packet: Path, output: Path, *, grants: dict, recipient: str) -> dict`. Decisions are `A|tie|B`; records bind both document and packet hashes, reviewer/time and revision sequence. Existing decisions are preserved as append-only versioned events, not overwritten.

- [x] **Step 1: Write stale packet/history/privacy/grant tests.** Use Release 1 packets/Release 4 PDF review fixtures, including incomplete pairs and no human decisions.

```python
def test_review_choices_do_not_include_model_inferred_winner():
    from core.research_reviews import append_decision
    with pytest.raises(ValueError, match="decision"):
        append_decision(Path("unused"), Path("unused"), "case-1", "model-winner",
            reviewer="Researcher", notes="", decided_at="2026-11-19T00:00:00Z")
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_reviews.py -q`.** Expected FAIL: missing journal module.
- [x] **Step 3: Implement validated immutable journal events and packet export.** Recheck exact paired hashes, human identity/time and sharing grants before publication; preserve earlier decisions if revised. Do not interpret missing decisions as ties or model judgments as human choices. Blinded exports exclude original run paths/engine/model labels/private mappings and reviewer identities; operator journal retains them locally.
- [x] **Step 4: Connect CLI packet/review commands without model calls.** Use the correct source/PDF representation from earlier plans; reject stale or incomplete pairs for final preferences, while allowing explicit review notes on partial drafts without manufacturing a scored pair.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_research_reviews.py python-app/tests/test_benchmark_comparison.py python-app/tests/test_engine_comparison.py -q`.** Expected all PASS for revised decisions, revoked human-sharing grants, malformed case IDs and A/B privacy.
- [ ] **Step 6: Commit Task 4 files:** `git add python-app/core/research_reviews.py python-app/tests/test_research_reviews.py python-app/benchmarks/labs/comparison.py python-app/benchmarks/research/benchmark.py`, then `git commit -m "feat: preserve hash-bound independent human review history"`.

### Task 5: Add an honest native Labs review workbench

**Files:** Create `python-app/core/research_quality_ui.py`, `python-app/tests/test_research_quality_ui.py`; modify `python-app/core/ui_main.py:Labs output`, `python-app/core/workers.py`, `python-app/README.md`; preserve `python-app/core/bench_ui.py` external rankings unchanged.

**Interfaces:** Produce `ResearchQualityPanel(parent=None)` with `runSelected`, `findingSelected`, `compareRequested`, `reviewRequested` signals, `.set_run(record: dict) -> None`, `.set_comparison(record: dict) -> None`, `.set_busy(busy: bool) -> None`. Use Task 1 adapter and Task 4 journal; worker callbacks consume actual existing engine/compile/comparison APIs. UI object names: `labsResearchQuality`, `labsQualityFindings`, `labsQualityCompare`, `labsHumanReview`, `labsQualityStop`.

- [x] **Step 1: Write offscreen widget and Qt-thread/keyboard tests.** Define a local QApplication fixture. Cover empty/unjudged/stale/failed/permission-denied states, exact finding navigation, private operator versus blinded export, Stop, unavailable external engine and provider selection never installing a worker.

```python
def test_unjudged_state_does_not_display_zero_score(qapp):
    from core.research_quality_ui import ResearchQualityPanel
    panel = ResearchQualityPanel()
    panel.set_run({"engine":"labs","quality":{"manuscript":"needs_review"},
        "coverage":{"independent_quality":None},"findings":[]})
    assert panel.judge_label.text() == "Not independently assessed"
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_quality_ui.py -q`.** Expected FAIL: missing workbench.
- [x] **Step 3: Implement bounded table/model-view workbench with Lato/Slate styling.** Label this research-run quality, not Artificial Analysis intelligence. Display separate material/measurement/manuscript/venue/human states, actual/pending/judged counts and cost/usage uncertainty. Show controlled/matched/descriptive labels only from verified profile flags, with mismatch details. Accessibility names and keyboard actions are required; panels resize without hiding critical findings.
- [x] **Step 4: Wire comparison/review/navigation and cancellable workers inside Labs.** Keep existing report/artifact and external model-ranking pages usable. Provider/live/setup/compile actions retain their explicit permission gates and free-only checks; no UI-thread model/container work. Consent revocation stops affected pending operations and retains partial outputs.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_research_quality_ui.py python-app/tests/test_bench_ui.py python-app/tests/test_labs_ui.py python-app/tests/test_ui_performance.py -q`.** Expected all PASS at 768/1024/1440-pixel desktop widths and with keyboard-only interaction; no new web/mobile app is introduced.
- [ ] **Step 6: Commit Task 5 files:** `git add python-app/core/research_quality_ui.py python-app/core/ui_main.py python-app/core/workers.py python-app/tests/test_research_quality_ui.py python-app/README.md`, then `git commit -m "feat: expose honest research quality review in Labs"`.

### Task 6: Report family-level fidelity, review coverage and resource matching

**Files:** Create `python-app/benchmarks/research/report.py`, `python-app/tests/test_research_benchmark_report.py`; modify `python-app/benchmarks/research/benchmark.py`, `README.md`, root `README.md`; add an offline integration test `python-app/tests/test_research_lab_acceptance.py`.

**Interfaces:** Produce `summarize(rows: list[dict], selected_cases: list[dict]) -> dict`, `write_report(root: Path, summary: dict, rows: list[dict]) -> None`. Reuse Release 1 `resource_match` for token-matching flags. Summary has separate coverage, deterministic fidelity, model judgment, human review, usage/cost and family records; it never infers a publication-readiness/win-rate score from missing judgments.
`resource_match(left_usage: dict, right_usage: dict) -> dict` is imported from `benchmarks.labs.comparison`; all engine `production_usage` uses `RunBudget.snapshot()` fields, including nullable `actual_tokens`. Repeats aggregate as attempts under their family/case, not extra independent selected cases.

- [x] **Step 1: Write aggregation and end-to-end fake-provider acceptance tests.** Include failed retries, repeated/detail variants, correct deterministic rejection of corrupt fixtures, unknown usage, no human decisions and actual consumption outside 5% despite equal caps. The integration test imports/approves/grants synthetic observations, exercises native/adapted fake transport, compiles via fake isolated runtime, creates paired evidence packets and records a real test-operator decision.

```python
def test_missing_human_reviews_remain_missing():
    from benchmarks.research.report import summarize
    s = summarize([], [{"id":"case-1","family":"accuracy"}])
    assert s["coverage"]["selected_cases"] == 1
    assert s["human_review"]["judged_pairs"] == 0
    assert s["human_review"]["win_rate"] is None
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_benchmark_report.py python-app/tests/test_research_lab_acceptance.py -q`.** Expected FAIL: missing report or integration contract.
- [x] **Step 3: Implement family-level summaries and readable output.** Group by declared project family rather than pretending repeats are independent domains. Keep all expected/failed/missing slots in their track's denominator; deterministic corruption detection is software fidelity, not successful manuscript completion. Display free-token usage and unknown cost honestly; use separately verified actual-token matching, model/human coverage and mismatch conditions. No hidden repeated runs or fabricated statistical certainty.
- [x] **Step 4: Document reproduction and run `python -m pytest python-app/tests -q`, `python python-app/benchmarks/labs/benchmark.py validate`, and `python python-app/benchmarks/research/benchmark.py validate`.** Expected all PASS and original v1 dataset hashes unchanged. Explicitly record that synthetic fixtures/fake engines prove integration, not live semantic quality or superiority over PaperOrchestra; actual human/live evaluation requires separate authorization.
- [ ] **Step 5: Commit Task 6 files:** `git add python-app/benchmarks/research/report.py python-app/benchmarks/research/benchmark.py python-app/benchmarks/research/README.md python-app/tests/test_research_benchmark_report.py python-app/tests/test_research_lab_acceptance.py README.md`, then `git commit -m "feat: report failure-aware research pipeline evaluation"`.

## Self-review and handoff

- [x] Spec coverage: bounded data, material suite, engines/tracks, review decisions, native UI and family-level reporting map to Tasks 1–6.
- [x] Step scan: exact APIs/fixtures/commands, no model request hidden in validation or UI selection.
- [x] Type consistency: earlier engine/registry/consent/comparison/resource interfaces are reused rather than reimplemented.
- [x] Review Focus: ranking confusion, missing/stale scores, gold/privacy, pseudo-independent retries and cancellation have owners.
- [x] Proportion: this describes deliverables and test contracts rather than writing a second benchmark/app implementation.
- [x] Execution authorized by the user’s implementation request; direct execution used without delegation.

Expert-curated full-text/novel project collection and statistically powered live studies remain separately authorized research work. Shipping a review workbench does not certify the underlying science.

## Execution outcome — implementation finished 2026-11-21

Tasks 1–6 are implemented and verified in the preserved current working tree.
Final full suite: **853 passed, 2 skipped, 18 subtests passed** (164.90 seconds).
Both validation CLIs pass, with the frozen v1 input hashes unchanged. The offline
material CLI retains all 15 attempts across 12 projects, including one interrupted
manifest-only attempt rather than hiding it. Fourteen assessed outcomes pass the
specified deterministic checks; missing manuscript/model/human quality remains
unassessed. No live model run, runtime installation/build, container or TeX process
was used as validation. See [implementation progress](2026-11-21-implementation-progress.md)
for evidence, initial-red history, current-workspace resume fixes and scope limits.

The six commit steps remain deferred to preserve unrelated user changes in the
mixed baseline. The referenced superpowers execution skills were not installed;
no delegation was used. Expert/live semantic studies and preparation of the
optional immutable local runtime remain separate operator-authorized work.
