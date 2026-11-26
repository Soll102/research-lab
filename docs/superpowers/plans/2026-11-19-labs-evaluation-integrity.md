# Labs Evaluation Integrity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enforce free-only model access and produce trustworthy frozen benchmark, resume, scoring and comparison records.

**Architecture:** Keep the existing CLI and production Crew stages. Add small transport-policy, run-budget and benchmark-provenance helpers; use them at existing call and artifact boundaries rather than writing a second pipeline. Generation, scoring and editorial judgments have separate identities.

**Tech Stack:** Python 3.11+, pytest, requests, standard-library Decimal/hashlib/threading/importlib.metadata.

**Spec:** [Release 1](../specs/2026-11-19-labs-evaluation-integrity-design.md), [approved parent](../specs/2026-11-19-labs-expansion-design.md).

## Global Constraints

- Python 3.11 or newer; PySide6 desktop; Windows is the primary platform.
- Only OpenRouter `:free` models in the app's validated free catalog may be called, including every fallback and judge.
- No direct Gemini/OpenAI provider mode, paid model fallback or model-suffix rewriting.
- Offline validation sends no model requests, installs no dependencies and executes no supplied code.
- Preserve frozen v1 benchmark inputs and all historical attempts and human decisions.
- Never serialize credentials in project files, checkpoints, manifests, prompts or exported packages.
- Benchmark defaults: 100,000 production tokens, 80 requests, 90 seconds per model step, 15 minutes per project/variant; ordinary app defaults remain unchanged.
- Invalid/missing usage remains unknown; reasoning already included in completion totals is not counted twice.
- Execution commits assume a clean, user-approved baseline containing the current working snapshot, including required untracked modules; HEAD alone is not that baseline. Establish isolation with using-git-worktrees at execution time, without stash/reset/discard of user work.

## Review Focus

- A typed paid model or malformed free-price row must fail before any HTTP request — Task 1.
- Concurrent retries, cancellation and unknown usage must not refund a sent request or reuse its token allowance — Task 2.
- Legacy, duplicate and nested-attempt records must not acquire verified pipeline completion — Task 3.
- A changed manuscript or differently ordered reference registry must not enter a falsely blinded matched packet — Task 5.
- Valid-looking excerpts with missing rubric axes or wrong source identities must remain unjudged — Task 6.

---

## File structure and shared interfaces

- `core/model_policy.py`: exact free-ID/endpoint policy and zero-price request routing.
- `core/run_budget.py`: thread-safe per-run request/token reservations and settled usage.
- `benchmarks/labs/provenance.py`: immutable generation identities and all-artifact preflight.
- `benchmarks/labs/scoring.py`: identity diagnostics and failure-aware deterministic scoring.
- `benchmarks/labs/comparison.py`: verified/descriptive comparison packets.
- `benchmarks/labs/benchmark.py`: orchestration, existing evidence-bank/judge functions and CLI compatibility.
- `tests/benchmark_fixtures.py`: `saved_run(root: Path, *, track: str = "writing", variant: str = "labs") -> Path`, a complete schema-2 fixture built from `BENCH.dataset()` without network calls; no gold is staged into writer inputs.

Imports in new tests follow existing `APP`/`sys.path` setup. New helper records are plain JSON-compatible dictionaries; hashes use sorted UTF-8 JSON with explicit schema version. `RunBudget` is the only shared class introduced by this plan.
Test files import `pytest`, `json`, `Path` and any used standard-library fixture tools explicitly. Local UI `qapp` fixtures in later plans return `QApplication.instance() or QApplication([])` after setting the offscreen platform before Qt import.

### Task 1: Close all paid/direct-provider model paths

**Files:** Create `python-app/core/model_policy.py`; modify `python-app/core/services.py:_post`, `python-app/core/budget.py:_price_is_free/discover_free_models`; test `python-app/tests/test_free_model_policy.py`; update `python-app/README.md` model policy.

**Interfaces:** Consume `budget.FREE_MODELS`, `budget.ModelInfo`, `config.OPENROUTER_ENDPOINT`. Produce `require_free_model(model: str, *, vision: bool = False) -> ModelInfo` and `zero_price_provider() -> dict` in `core/model_policy.py`. Return the catalog object or raise `ValueError`; never resolve aliases.

- [x] **Step 1: Write failing free-price and transport tests.** Include the following test and parametrized rejected models: a paid base slug, `openrouter/free`, unknown `made-up/model:free`, whitespace-wrapped IDs and `:free:nitro`. Monkeypatch `requests.post` to assert zero calls on rejection.

```python
@pytest.mark.parametrize("value", [None, "", True, False, "NaN", "-1", "0.01"])
def test_unknown_or_nonzero_prices_are_not_free(value):
    from core import budget
    assert not budget._price_is_free({"prompt": value, "completion": "0"})
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_free_model_policy.py -q`.** Expected FAIL: malformed pricing currently counts as zero, or the new policy module is missing.
- [x] **Step 3: Implement `require_free_model` and `zero_price_provider` in `core/model_policy.py`.** Require exact suffix and catalog membership; `vision=True` additionally requires `ModelInfo.vision`. Return `{"max_price":{"prompt":0,"completion":0,"request":0,"image":0}}` from the second function. The documented OpenRouter provider-routing contract supports these caps; keep app/provider credentials out of return values.
- [x] **Step 4: Update `_price_is_free(pricing: dict) -> bool` and `services._post(...)`.** Validate present nonempty prompt/completion prices using finite, nonnegative Decimal values equal to zero; reject booleans. Revalidate the ID and exact OpenRouter endpoint immediately before every POST, and attach the zero-price provider policy for streaming, complete and retry calls. Do not add a `models` fallback array or strip `:free`.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_free_model_policy.py python-app/tests/test_quota.py python-app/tests/test_request_deadlines.py -q`.** Expected all PASS, including accepted free request payload, free vision rejection and paid retries never being sent.
- [ ] **Step 6: Commit only Task 1 files:** `git add python-app/core/model_policy.py python-app/core/services.py python-app/core/budget.py python-app/tests/test_free_model_policy.py python-app/README.md`, then `git commit -m "fix: enforce OpenRouter free-only model transport"`.

### Task 2: Account bounded production requests and tokens

**Files:** Create `python-app/core/run_budget.py`; modify `python-app/core/crew.py:Crew.__init__/ask/_record_response_usage`, `python-app/core/services.py:_usage_of/retry usage receipts`, `python-app/core/crew_state.py:checkpoint/resume`; test `python-app/tests/test_run_budget.py`.

**Interfaces:** Produce `RunBudget(max_tokens: int = 100000, max_requests: int = 80, deadline: float | None = None)`, `.reserve(request_id: str, prompt_bound: int, max_output: int) -> None`, `.settle(request_id: str, usage: dict | None) -> None`, `.snapshot() -> dict`, `RunBudget.restore(record: dict, *, deadline: float | None) -> RunBudget`, and `prompt_upper_bound(messages: list[dict]) -> int`. Add optional `Crew(..., production_budget: RunBudget | None = None)`; default None preserves ordinary app limits.

- [x] **Step 1: Write reservation/retry/concurrency tests.** Pin duplicate-ID idempotence, racing reservations, cancellation after send, restored consumption and over-budget actual usage. Use a fake clock, not sleeps.
  Also pin `services._usage_of({})["usage_complete"] is False` versus an explicitly reported zero prompt/completion usage being complete; implicit missing counters are not observed zeros.

```python
def test_unknown_response_does_not_refund_sent_allowance():
    from core.run_budget import RunBudget
    ledger = RunBudget(max_tokens=100, max_requests=2)
    ledger.reserve("r1", 30, 40)
    ledger.settle("r1", None)
    assert ledger.snapshot()["usage_complete"] is False
    assert ledger.snapshot()["remaining_tokens"] == 30
```

- [ ] **Step 2: Run `python -m pytest python-app/tests/test_run_budget.py -q`.** Expected FAIL: missing module/class.
- [x] **Step 3: Implement the declared budget API.** Use an RLock, unique request receipts and nonnegative integer counters. `usage` uses existing `{prompt,total,reasoning}` keys: `total` is completion including reasoning. Unknown usage retains the reservation; duplicate settlement never double-counts. Use a conservative serialized UTF-8 byte bound plus 1,024 tokens per message for prompt reservations, including encoded media; declare bound/actual discrepancy explicitly rather than pretending an exact tokenizer. Raise `budget.BudgetExhausted` on exhausted limits or measured overrun.
  Snapshot keys are `schema`, `max_tokens`, `max_requests`, `requests`, `actual_tokens`, `remaining_tokens`, `usage_complete`, `over_budget`, `receipts`; `actual_tokens` is null when any sent request lacks reliable usage, never its reserved estimate.
- [x] **Step 4: Connect the optional ledger to `Crew.ask` and transport retry callbacks.** Add `usage_complete` to `_usage_of(j: dict) -> dict` without removing its legacy counters; it is true only for explicit valid nonnegative integer prompt/completion counters. Preserve actual request IDs and usage presence in each retry receipt, settle per POST rather than an aggregate final response, and retain unknown failures. Persist/restore benchmark consumption without resetting the total token cap; ordinary app request-resume semantics remain unchanged. Never bypass the existing global `B.BUDGET` quota.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_run_budget.py python-app/tests/test_quota.py python-app/tests/test_long_run.py -q`.** Expected all PASS; the tests must exercise production reservation callbacks, not a monkeypatched replacement for `Crew.ask`.
- [ ] **Step 6: Commit only Task 2 files:** `git add python-app/core/run_budget.py python-app/core/crew.py python-app/core/services.py python-app/core/crew_state.py python-app/tests/test_run_budget.py`, then `git commit -m "feat: add persistent production budget receipts"`.

### Task 3: Bind generation identity and immutable attempt status

**Files:** Create `python-app/benchmarks/labs/provenance.py`, `python-app/tests/benchmark_fixtures.py`, `python-app/tests/test_benchmark_integrity.py`; modify `python-app/benchmarks/labs/benchmark.py:run`, `python-app/benchmarks/labs/audit.py`.

**Interfaces:** Produce `generation_identity(app: Path, harness: Path, production_config: dict) -> dict`, `identity_sha256(identity: dict) -> str`, `preflight_run(root: Path, *, allow_legacy: bool = False) -> dict`. Preflight returns the loaded validated results, never repairs files. Generation identity includes sorted `core/*.py` hashes, harness hash, Python/dependency versions and production settings, but never credentials/judge outcomes.

- [x] **Step 1: Write schema-2 fixture helper and corruption tests.** `saved_run` writes manifest/input/report/registry/attempt receipts under its supplied root with the real frozen dataset identities. Tests mutate one artifact at a time and compare directory bytes before/after failed preflight.

```python
def test_changed_registry_is_rejected_before_resume(tmp_path):
    from benchmark_fixtures import saved_run
    from benchmarks.labs.provenance import preflight_run
    root = saved_run(tmp_path / "run")
    (root / "cases/attention-sparse/benchmark_papers.json").write_text("[]", encoding="utf8")
    with pytest.raises(ValueError, match="registry"):
        preflight_run(root)
```

- [ ] **Step 2: Run `python -m pytest python-app/tests/test_benchmark_integrity.py -q`.** Expected FAIL: missing provenance helper.
- [x] **Step 3: Implement the declared identity/preflight functions.** New manifests use schema 2; case rows bind `generation_sha256`, `attempt_rel`, report/registry hashes and `execution_receipt` with frozen status and a sorted-JSON receipt hash. Preflight verifies known selected IDs, no duplicates/missing scored rows in complete suites, safe paths/no links, datasets, receipts and all scored artifact hashes before returning. Interrupted suites explicitly report pending IDs rather than manufacture rows.
  Keep variant/engine treatment outside `production_config`'s shared identity; allowlist model/settings/budgets/cutoff fields rather than serializing arbitrary config. Declare `suite_status: in_progress|complete` so pending selected cases are valid only in interrupted suites.
- [x] **Step 4: Wire schema-2 `run` and resume.** Default benchmark limits match Task 2; snapshot exact dataset bytes once. Call preflight before API-key access, writes or requests. Block changed-generation resume; legacy `allow_legacy=True` supports read-only/descriptive inspection but cannot certify a controlled resume. Record each attempt identity and frozen execution receipt, and teach `audit.py` to check them without altering historical outputs.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_benchmark_integrity.py python-app/tests/test_labs_artifact_audit.py -q`.** Expected PASS for code/environment drift, duplicate/unknown IDs, pending rows, absolute/linked attempts and legacy unknown execution provenance.
- [ ] **Step 6: Commit only Task 3 files:** `git add python-app/benchmarks/labs/provenance.py python-app/benchmarks/labs/benchmark.py python-app/benchmarks/labs/audit.py python-app/tests/benchmark_fixtures.py python-app/tests/test_benchmark_integrity.py`, then `git commit -m "fix: freeze benchmark generation and attempt provenance"`.

### Task 4: Penalize invalid citations and keep rescoring failure-aware

**Files:** Create `python-app/benchmarks/labs/scoring.py`, `python-app/tests/test_benchmark_scoring.py`; modify `python-app/benchmarks/labs/benchmark.py:evaluate/rescore/aggregate/publish`.

**Interfaces:** Produce `citation_diagnostics(indices: set[int], papers: list[dict], required: list[str], relevant: list[str]) -> dict` and `rescore_run(root: Path) -> dict`. Consume Task 3 preflight/receipts. Scorer history is stored as a new assessment record with scorer hash/version; original production status and generation identity remain immutable.

- [x] **Step 1: Write invalid-ID and nested-attempt tests.** Include code/reference-list exclusion, empty-source semantics, failed cases in denominators and stale judge invalidation.

```python
def test_invalid_citation_lowers_precision():
    from benchmarks.labs.scoring import citation_diagnostics
    score = citation_diagnostics({1, 99}, [{"id":"a"}], ["a"], ["a"])
    assert score["precision"] == 0.5
    assert score["must_cite_recall"] == 1.0
    assert score["bad_indices"] == [99]
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_benchmark_scoring.py -q`.** Expected FAIL: missing scorer helper.
- [x] **Step 3: Implement diagnostics and immutable rescoring.** Precision denominator includes unique invalid indices as invalid identities. Preserve `execution_receipt` status on rescoring; unknown legacy status cannot count as verified complete. Never reload an arbitrary later `run.json` to upgrade production status. Validate report/registry first and keep prior score/usage/error assessments in history.
- [x] **Step 4: Wire existing CLI scoring/publication functions to the helper.** Keep v1 dataset bytes and empty-evidence diagnostics intact; expose scorer identity, completion/quality distinction and selected/pending/failed/judged denominators in JSON and readable reports.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_benchmark_scoring.py python-app/tests/test_labs_paper_benchmark.py -q`.** Expected all PASS, with failed nested attempts remaining failed and no source hash mutation.
- [ ] **Step 6: Commit only Task 4 files:** `git add python-app/benchmarks/labs/scoring.py python-app/benchmarks/labs/benchmark.py python-app/tests/test_benchmark_scoring.py`, then `git commit -m "fix: keep benchmark diagnostics and completion honest"`.

### Task 5: Produce truthful matched/descriptive review packets

**Files:** Create `python-app/benchmarks/labs/comparison.py`, `python-app/tests/test_benchmark_comparison.py`; modify `python-app/benchmarks/labs/benchmark.py:compare/main`, `python-app/benchmarks/labs/README.md`.

**Interfaces:** Produce `compare_runs(left: Path, right: Path, output: Path, *, profile: str = "controlled_ablation", representation: str = "source_text") -> dict` and `resource_match(left_usage: dict, right_usage: dict) -> dict`. Consume Task 3 preflight and Task 4 immutable scores. Usage records use Task 2 snapshot fields. Initially support controlled native Markdown ablations and descriptive packets; reject a requested `matched_engine_study` until Release 4's document contract exists, never falsely certify it.

- [x] **Step 1: Write packet privacy/order and generation mismatch tests.** Verify same-code writing registries must match, descriptive mode enumerates differences, changed reports fail even in descriptive mode, and existing output/decisions cannot be overwritten.

```python
def test_packets_include_each_numbered_registry(tmp_path):
    from benchmark_fixtures import saved_run
    from benchmarks.labs.comparison import compare_runs
    a = saved_run(tmp_path / "a", variant="labs")
    b = saved_run(tmp_path / "b", variant="single-pass")
    compare_runs(a, b, tmp_path / "comparison")
    assert (tmp_path / "comparison/review/attention-sparse/A.sources.json").is_file()
    assert (tmp_path / "comparison/review/attention-sparse/B.sources.json").is_file()
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_benchmark_comparison.py -q`.** Expected FAIL: missing comparison module.
- [x] **Step 3: Implement the comparison profile and packet contract.** Require equal generating identity/production config/dataset/case order and writing registry; missing judged cases remain missing. Report separately `controlled_ablation_verified`, `matched_engine_study_verified` (false here), mismatch codes and representations. Create per-label registries, context and blank decisions; hide model/engine/run-path mappings under `private/`. Assign A/B oppositely across sparse/dense topic siblings, with deterministic family ordering.
- [x] **Step 4: Implement `resource_match(left_usage: dict, right_usage: dict) -> dict` in the same module.** Return `equal_production_token_budget` only for equal caps and non-overrun complete usage; return `actual_token_matched` only for complete positive actual totals satisfying `abs(A-B)/max(A,B) <= 0.05`. Unknown/over-budget usage prevents certification; never impute money or actual tokens from caps. Tests pin 100,000 versus 94,000 as unmatched and 100,000 versus 95,000 as matched.
- [x] **Step 5: Wire `compare --profile controlled_ablation|descriptive` and document legacy inspection.** Unmatched verified requests fail without writes; descriptive review still validates all hashes and never infers a win rate.
- [x] **Step 6: Run `python -m pytest python-app/tests/test_benchmark_comparison.py python-app/tests/test_labs_paper_benchmark.py -q`.** Expected all PASS, including incomplete pairs, registry permutations, actual-token matching and protected decisions.
- [ ] **Step 7: Commit only Task 5 files:** `git add python-app/benchmarks/labs/comparison.py python-app/benchmarks/labs/benchmark.py python-app/tests/test_benchmark_comparison.py python-app/benchmarks/labs/README.md`, then `git commit -m "feat: add provenance-checked benchmark review packets"`.

### Task 6: Strengthen judge contracts and release verification

**Files:** Modify `python-app/benchmarks/labs/benchmark.py:judge_result/assess/calibration_controls/review`, `python-app/benchmarks/labs/README.md`; create `python-app/tests/test_benchmark_judge_contract.py`; update affected existing judge fixtures in `python-app/tests/test_labs_paper_benchmark.py`.

**Interfaces:** Retain `judge_result(raw: str, report: str, sources: dict, bank: dict | None = None) -> dict` and `assess(...)`; introduce rubric version 3 and `kind: source_claim|editorial|evidence_gap`. `material_claim` is rejected until Release 2 supplies its approved bank. Supported source findings require source identity/quote; scores require all six axis findings and finite 0–5 values.

- [x] **Step 1: Write complete-axis and wrong-attribution contract tests.** Use one literal manuscript excerpt for editorial axes and exact source text for grounded findings; this tests structural binding, not semantic model intelligence.

```python
def test_missing_axis_cannot_receive_a_full_quality_score():
    from benchmarks.labs import benchmark as bench
    raw = json.dumps({"scores": {a:5 for a in bench.AXES}, "findings":[
        {"axis":"clarity", "kind":"editorial", "excerpt":"Draft", "message":"Readable"}]})
    with pytest.raises(ValueError, match="axis"):
        bench.judge_result(raw, "Draft", {})
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_benchmark_judge_contract.py -q`.** Expected FAIL: current single finding permits all six scores.
- [x] **Step 3: Implement rubric-3 validation and prompts.** Preserve malformed attempts/null outcomes and require matching rubric/model calibration. Add independently labeled controls for swapped source, fabricated results, omitted limitations and incompatible hardware ranking; do not hardcode a judge's semantic verdict as a software test. Corrective turns and all judges still use Task 1 free-only policy and separately charged requests.
- [x] **Step 4: Run `python -m pytest python-app/tests -q` and `python python-app/benchmarks/labs/benchmark.py validate`.** Expected all regressions PASS and the original 10-case/8-source dataset hashes unchanged. Check CLI help and doc links offline; no calibration/run/review request is authorized by this plan.
- [ ] **Step 5: Commit only Task 6 files:** `git add python-app/benchmarks/labs/benchmark.py python-app/benchmarks/labs/README.md python-app/tests/test_benchmark_judge_contract.py python-app/tests/test_labs_paper_benchmark.py`, then `git commit -m "feat: require complete grounded benchmark assessments"`.

## Self-review and handoff

- [x] Spec coverage: generation, free routing, total budgets, resume, diagnostics, statuses, packet privacy and rubric controls map to Tasks 1–6.
- [x] Step scan: named functions/tests/commands are explicit; implementation bodies remain for the engineer.
- [x] Type consistency: `RunBudget`, receipt keys and comparison flags are defined once and consumed unchanged.
- [x] Review Focus: each listed condition has an owning task/test requirement.
- [x] Proportion: this plan describes interfaces/acceptance, not the full implementation.
- [x] Execution authorized by the user’s implementation request; direct execution used without delegation.

External engine matched studies are intentionally owned by Release 4; material claim anchors by Release 2; human win-rate/statistical analysis by Release 5. These are scope boundaries, not claims that Release 1 implements them.

## Implementation verification — 2026-11-21

Phase 1 implementation finished. Full offline regression: **672 passed and 18 subtests passed**; final targeted budget/deadline/provenance/judge regression: **82 passed and 18 subtests passed**. The 10-case/8-source frozen dataset hashes remain unchanged. No live requests or dependency installation were used. Initial-red runs for Tasks 2–3 were not captured and are not retrospectively claimed. Per-task commits are deferred because the existing mixed working snapshot includes required untracked user work; no files were staged. Detailed evidence is in [implementation progress](2026-11-21-implementation-progress.md).

## Final implementation verification — finished 2026-11-21

All product tasks in this phase are implemented in the preserved current working
tree. Cross-phase final verification: **853 passed, 2 skipped, 18 subtests passed**.
See [implementation progress](2026-11-21-implementation-progress.md) for this
phase’s milestone results and the final scope. Commit steps remain deferred for
the mixed user baseline. Unchecked initial-red history steps indicate evidence
that was not captured, not pending product changes. No live provider evaluation,
runtime installation/build, container or TeX execution is claimed.
