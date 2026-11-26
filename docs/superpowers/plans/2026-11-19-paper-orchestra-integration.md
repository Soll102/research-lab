# PaperOrchestra Free-Only Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a usable, isolated adapted PaperOrchestra writer using only the app's validated OpenRouter free models.

**Architecture:** Keep Labs as the default and share approved material/result/venue contracts. Run pinned upstream algorithms in an optional keyless Docker worker, replacing model/retrieval/compile/table boundaries with explicitly versioned adapters. A parent-owned stdin/stdout JSONL broker handles all provider/source requests; the worker has no network access.

**Tech Stack:** Python 3.11+, standard-library JSON/threading/queues/subprocess/secrets, requests via existing Crew transport, PyMuPDF, optional locked Docker worker; pytest fake protocols/runtimes.

**Spec:** [Release 4](../specs/2026-11-19-paper-orchestra-integration-design.md), [approved parent](../specs/2026-11-19-labs-expansion-design.md). The pipe broker is the concrete transport implementation of the approved keyless per-job broker; no exposed HTTP server or worker-provider egress is needed.

## Global Constraints

- Python 3.11 or newer; PySide6 desktop; Windows is the primary platform.
- Only OpenRouter `:free` models in the app's validated free catalog may be called, including every fallback and judge.
- No direct Gemini/OpenAI provider mode, paid model fallback or model-suffix rewriting.
- Supported engines are `labs|paper_orchestra_adapted`; `paper_orchestra_native` and direct provider credentials are rejected.
- Upstream pin is `d9bae997e793a015ed38bb1605be9eb58c00284f` from `https://github.com/google-research/paper-orchestra`.
- External mode initially supports `paper_from_existing_results`, consented existing figures, and no arbitrary generated plotting code.
- Imported logs must never be marked as locally executed merely to unlock Results sections.
- Never serialize credentials in project files, checkpoints, manifests, prompts or exported packages.
- Preserve Apache-2.0 notices when distributing adapted upstream code and record every adaptation.
- Offline validation sends no model requests, installs no dependencies and executes no supplied code.
- Execute after Releases 1–3 and their approved current-snapshot/worktree precautions. No automatic installation on startup/selection and no silent native-engine fallback.

## Review Focus

- Ambient `.env`, paid model IDs or stock Gemini/OpenAI utility calls must not escape the broker — Tasks 1–3.
- Interleaved literature-agent replies, nonce replay and revoked grants must not cross job/role boundaries — Task 2.
- Upstream false success, destructive retries and rewritten measurement tables must not certify completion — Task 3.
- Missing Docker or partial/cancelled runs must remain inspectable without disabling native Labs — Tasks 4 and 6.
- Cross-engine extraction/format differences and unmatched actual models must not be certified as a Labs ablation — Task 5.

---

## File structure

New tests explicitly import pytest, `sys`, `Path`, `json`, `shutil` and `SimpleNamespace` where used, and prepend `Path(__file__).resolve().parents[1]` to `sys.path` before importing `core`, `tools` or `benchmarks`. UI tests define a local offscreen QApplication fixture; no ambient app/key dependency is assumed.

- `core/research_engines.py`: common request/result contracts and native Labs dispatch.
- `core/orchestra_jobs.py`: approved material staging and adapted engine requests.
- `core/orchestra_broker.py`: scoped JSONL model/source transport using a per-job Crew instance.
- `tools/orchestra_worker/protocol.py`, `adapter.py`, `runner.py`: concurrent pipe client and pinned upstream boundary replacement.
- `tools/orchestra_worker/Dockerfile`, `requirements.lock`, `upstream_manifest.json`, `NOTICE`, `build_runtime.py`: explicitly installed optional reproducible worker and licensing.
- `core/research_documents.py`: bounded PDF/TeX review extraction and anchored document identity.
- `core/orchestra_ui.py`: minimal desktop setup/engine/cancel/artifact controls.
- Existing `isolated_jobs.py`, `Crew`, `workers.py`, `ui_main.py`, benchmark comparison/CLI: small integration points.
- `tests/orchestra_fixtures.py`: `orchestra_request(**overrides) -> dict`, `engine_result(**overrides) -> dict`, defined in Task 1 with complete schema-1 synthetic request/result records and reused across Tasks 2–5.

### Task 1: Define engine contracts and stage only approved material

**Files:** Create `python-app/core/research_engines.py`, `python-app/core/orchestra_jobs.py`, `python-app/tests/orchestra_fixtures.py`, `python-app/tests/test_orchestra_jobs.py`; modify `python-app/core/isolated_jobs.py` supported job kind.

**Interfaces:** Produce `validate_engine_request(request: dict) -> dict`, `run_engine(request: dict, *, api_key: str, should_stop: Callable[[], bool], on_progress: Callable[[dict], None] | None = None) -> dict`, `make_orchestra_request(project: dict, inventory: dict, registry: dict, approval: dict, sources: list[dict], venue: dict, *, model: str, reflection_model: str, limits: dict, grants: dict) -> dict`, `stage_orchestra_inputs(request: dict, base: Path, output: Path) -> dict`.

Request fields: `schema:1`, job ID, engine, upstream pin/adaptation hash, project/approval/registry hashes, selected material artifacts, source policy/registry, venue, exact model IDs, grant references and finite limits. Result fields: `schema:1`, engine, `execution_status:complete|interrupted|failed|unavailable`, document `{format:markdown|latex,path,sha256}`, allowlisted artifacts/source map, completed stages, production usage and quality findings. No keys/tokens/absolute private paths are persisted.

- [x] **Step 1: Write complete synthetic request/result helpers and request/free-model/consent/staging tests.** `orchestra_request` supplies job `job-a`, approved/shared artifact hashes, frozen sources/venue, declared free models/caps and the exact pinned upstream revision; `engine_result` supplies matching shared host/material/model/venue/review/resource fields and engine-specific document/install identities. Reject unsupported modes/engines, invalid free vision capability and evaluator-gold/original-paper staging.

```python
def test_direct_upstream_provider_mode_is_not_supported():
    from core.research_engines import validate_engine_request
    with pytest.raises(ValueError, match="engine"):
        validate_engine_request({"schema":1,"engine":"paper_orchestra_native"})
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_orchestra_jobs.py -q`.** Expected FAIL: missing engine/job modules.
- [x] **Step 3: Implement the request validator and deterministic staging.** Reuse Release 1 model policy and Release 2 grants; both writer and internal reflection default to `nvidia/nemotron-3.5-super-vl:free`, whose current catalog entry supports vision, subject to current validated catalog/capability checks. Independent text judging may use `nvidia/nemotron-3-ultra-550b-a55b:free` but it is not assumed vision-capable. Generate upstream `idea_sparse.md` and `experimental_log.md` from authorized ideas/observations/trial context and bind their hashes. Preserve raw material only when separately authorized; never stage `.env`, undeclared files or `original_paper.pdf` from evaluation data.
  Raw material enters a worker only with an active provider-sharing grant for that exact material; observation approval, a human-review grant or a derived-only grant is not permission to copy its raw ancestor.
- [x] **Step 4: Implement native/adapted dispatch contracts.** Native Labs uses real `Crew.run()`/existing-results state and returns the normalized envelope; adapted dispatch initially reports explicit unavailable until Task 4 supplies the runtime. Engine changes create a new attempt, never reuse another engine's checkpoint. Unknown completion/audit coverage stays unresolved.
- [x] **Step 5: Run the Task 1 test command again.** Expected all PASS for immutable output staging, denied/raw versus shared-derived data and contained file paths.
- [ ] **Step 6: Commit Task 1 files:** `git add python-app/core/research_engines.py python-app/core/orchestra_jobs.py python-app/core/isolated_jobs.py python-app/tests/orchestra_fixtures.py python-app/tests/test_orchestra_jobs.py`, then `git commit -m "feat: define free-only research engine job contracts"`.

### Task 2: Route all external model/source work through a scoped host broker

**Files:** Create `python-app/core/orchestra_broker.py`, `python-app/tools/orchestra_worker/protocol.py`, `python-app/tests/test_orchestra_broker.py`; modify `python-app/core/crew.py:__init__/ask` for per-instance role pools and `python-app/core/isolated_jobs.py` structured pipe dispatch.

**Interfaces:** Produce `OrchestraBroker(request: dict, crew: Crew, capability: str)` with `.handle(message: dict) -> dict` and `.close() -> None`. Extend `Crew(..., role_models: dict[str, list[str]] | None = None)` without mutating `B.ROLE_MODELS`. Worker API: `BrokerClient.exchange(kind: str, payload: dict) -> dict`. Messages use `{schema:1,job_id,request_id,capability,kind,payload}`; kinds are `model|sources|fulltext|progress`. Responses have the same request ID and explicit status/usage; secrets are not logged.

- [x] **Step 1: Write fake-broker tests.** Pin model allowlists, nonce replay, job/role mismatch, quota/retry accounting, revoked consent, cancellation, reverse-order replies and simultaneous jobs with different model choices.

```python
def test_wrong_job_cannot_spend_provider_quota(monkeypatch):
    from core.orchestra_broker import OrchestraBroker
    from orchestra_fixtures import orchestra_request
    calls = []
    crew = SimpleNamespace(ask=lambda *a, **k:calls.append(a))
    broker = OrchestraBroker(orchestra_request(job_id="job-a"), crew, "ephemeral")
    result = broker.handle({"schema":1,"job_id":"job-b","request_id":"r1",
        "capability":"ephemeral","kind":"model","payload":{}})
    assert result["status"] == "denied"
    assert calls == []
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_orchestra_broker.py -q`.** Expected FAIL: missing broker/client.
- [x] **Step 3: Implement job/nonce/role validation and per-instance free-model routing.** Roles are `orchestra_outline|orchestra_literature|orchestra_writer|orchestra_reflection`; map them only to request-declared validated `:free` IDs. Use `Crew.ask(..., include_run_memory=False, include_workspace_context=False)` with these broker-specific roles, so unrelated native writer/context injection is not triggered. Existing zero-price `_post`, global quota, production ledger, request deadlines and current grants remain mandatory for each provider call.
- [x] **Step 4: Implement concurrent pipe request correlation and frozen source replies.** Use one stdin reader/demultiplexer and a locked protocol writer with per-request pending queues; keep upstream logs on stderr. Bound pending broker work to 3 concurrent requests and finite message/output bytes. Host source callbacks return declared registry/frozen text only in benchmark mode; no caller URL, filesystem read or direct provider endpoint. Capabilities are per-job ephemeral values and absent from manifests/argv/error logs.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_orchestra_broker.py python-app/tests/test_run_budget.py python-app/tests/test_free_model_policy.py -q`.** Expected all PASS; interleaved replies and retries must be accounted once and global role pools unchanged.
- [ ] **Step 6: Commit Task 2 files:** `git add python-app/core/orchestra_broker.py python-app/tools/orchestra_worker/protocol.py python-app/core/crew.py python-app/core/isolated_jobs.py python-app/tests/test_orchestra_broker.py`, then `git commit -m "feat: broker isolated writer calls through free OpenRouter models"`.

### Task 3: Adapt pinned upstream boundaries without disguising changes

**Files:** Create `python-app/tools/orchestra_worker/adapter.py`, `runner.py`, `upstream_manifest.json`, `NOTICE`, `python-app/tests/test_orchestra_adapter.py`; extend `python-app/core/orchestra_jobs.py` canonical table staging.

**Interfaces:** Produce `install_adapters(client: BrokerClient, job: dict, upstream_root: Path) -> dict`, `run_upstream(job: dict, upstream_root: Path, output: Path, client: BrokerClient) -> dict`, `enforce_canonical_tables(tex: str, tables: dict[str, str]) -> str`. Adapter manifest lists exact patched entrypoints, upstream SHA and local source hashes. Worker entrypoint is the upstream single-paper path, not its batch code requiring original PDFs.

- [x] **Step 1: Write fake-upstream contract tests.** Fake functions have the pinned text/image/PDF utility signatures and a writer returning False with a stale PDF. Test direct SDK functions are never called, supplied source identities are retained, and refinement cannot overwrite a canonical table.

```python
def test_refinement_cannot_override_canonical_table():
    from tools.orchestra_worker.adapter import enforce_canonical_tables
    tex = "% LABS_TABLE_BEGIN t1\nwrong numeric table\n% LABS_TABLE_END t1"
    result = enforce_canonical_tables(tex, {"t1":"canonical measured table"})
    assert "wrong numeric table" not in result
    assert "canonical measured table" in result
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_orchestra_adapter.py -q`.** Expected FAIL: missing adapter.
- [x] **Step 3: Implement explicit upstream compatibility shims.** Install broker-backed model/JSON parsing/source/full-text functions before importing upstream agent modules; preserve expected response `{raw_response,parsed_response}` shapes. Do not rename free model IDs to trigger upstream heuristics. Replace unsafe compile/plot execution boundaries with fixed isolated tools/unsupported-capability errors; no stock Gemini/OpenAI/network SDK call is reachable. Inspect all imported aliases at the pinned revision, not just one module attribute.
- [x] **Step 4: Implement canonical-table preservation and output validation.** Stage TeX tables derived from Release 3 canonical observations, with exact `% LABS_TABLE_BEGIN <id>`/`% LABS_TABLE_END <id>` blocks. Reinsert/validate after section writing and every refinement; unknown/duplicated/removed required blocks create issues, not invented substitutes. Validate actual Boolean success, completed stages, fresh documents/assets and compiler findings. Upstream cleanup is confined to a fresh job root; raw failures remain preserved.
- [x] **Step 5: Run the Task 3 test command again.** Expected all PASS, including changed upstream hashes, unsupported image models, false CLI success, template/citation-map mismatches and direct-provider denial. Shipping adapted code requires preserved Apache-2.0 copyright/license plus NOTICE explaining each boundary change.
- [ ] **Step 6: Commit Task 3 files:** `git add python-app/tools/orchestra_worker/adapter.py python-app/tools/orchestra_worker/runner.py python-app/tools/orchestra_worker/upstream_manifest.json python-app/tools/orchestra_worker/NOTICE python-app/core/orchestra_jobs.py python-app/tests/test_orchestra_adapter.py`, then `git commit -m "feat: adapt pinned PaperOrchestra boundaries with explicit provenance"`.

### Task 4: Install and run the optional keyless worker explicitly

**Files:** Create `python-app/tools/orchestra_worker/Dockerfile`, `requirements.lock`, `build_runtime.py`, `python-app/tests/test_orchestra_runtime.py`; modify `python-app/core/research_engines.py`, `python-app/core/orchestra_jobs.py`, `python-app/core/isolated_jobs.py`, `python-app/README.md`.

**Interfaces:** Produce `orchestra_runtime_diagnostic(manifest: dict) -> dict` and `run_orchestra(request: dict, *, crew: Crew, should_stop: Callable[[], bool], on_progress: Callable[[dict], None] | None = None) -> dict` in `core/orchestra_jobs.py`; setup CLI `python python-app/tools/orchestra_worker/build_runtime.py --install` is explicit, while `--check` performs local diagnostics only.

- [x] **Step 1: Write fake-runtime tests.** Cover absent Docker/image, no automatic build/pull, key stripping, network-none flags, bounded staging/logs, process cancellation and partial artifacts.

```python
def test_unavailable_runtime_does_not_launch_native_fallback(monkeypatch):
    from core.orchestra_jobs import orchestra_runtime_diagnostic
    monkeypatch.setattr(shutil, "which", lambda name:None)
    result = orchestra_runtime_diagnostic({"image_digest":"sha256:"+"0"*64})
    assert result["status"] == "unavailable"
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_orchestra_runtime.py -q`.** Expected FAIL: missing runtime functions.
- [x] **Step 3: Implement optional pinned image/setup checks.** Use the exact upstream commit and adapted manifest, resolve and record authentic image/dependency hashes during separately authorized installation, and reject mismatches on every job. Build from an allowlisted fresh context containing verified upstream files, adapters, locks and license notices, never the user's entire repository/home or `.env`. Do not add worker-only packages to app requirements or automatically install on selection. Required upstream packages may exist inside the image, but their direct provider utilities remain disconnected and network-disabled.
- [x] **Step 4: Wire `run_orchestra` through Release 3 `run_isolated` and Task 2 broker.** Worker network is none; all model/source traffic is parent-controlled pipes. No host `.env`, Docker socket or full workspace mount. Persist normalized engine-owned TeX/BibTeX/PDF/asset/source-map/usage/quality artifacts, deny unsafe output, and retain partial interrupted/failed attempts. Missing required stages/audit coverage cannot become a reviewed draft.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_orchestra_runtime.py python-app/tests/test_orchestra_adapter.py python-app/tests/test_isolated_research_jobs.py -q`.** Expected all PASS. Actual installation/container/LLM smoke checks are not authorized by these fake-runtime tests.
- [ ] **Step 6: Commit Task 4 files:** `git add python-app/tools/orchestra_worker/Dockerfile python-app/tools/orchestra_worker/requirements.lock python-app/tools/orchestra_worker/build_runtime.py python-app/core/research_engines.py python-app/core/orchestra_jobs.py python-app/core/isolated_jobs.py python-app/tests/test_orchestra_runtime.py python-app/README.md`, then `git commit -m "feat: run optional PaperOrchestra in a keyless isolated worker"`.

### Task 5: Normalize document review and certify only matched engine studies

**Files:** Create `python-app/core/research_documents.py`, `python-app/tests/test_research_documents.py`, `python-app/tests/test_engine_comparison.py`; modify `python-app/benchmarks/labs/comparison.py`, `benchmark.py` CLI/evidence bank.

**Interfaces:** Produce `extract_pdf_review(path: Path) -> dict`, `extract_tex_review(path: Path) -> dict`, `verify_engine_match(left: dict, right: dict) -> dict` in `core/research_documents.py`; extend Release 1 `compare_runs` to accept `profile="matched_engine_study", representation="pdf"`. Review records bind original PDF/text hashes, extractor/version, page/paragraph locations and coverage; TeX is never renamed as original Markdown.

- [x] **Step 1: Write format/capability/comparison tests.** Use bounded fixture PDFs with no private data and fake extraction records for cancellation/failure; test mismatched sources/actual models/venue/caps and missing usage.

```python
def test_matched_engine_flag_is_not_an_ablation_flag():
    from core.research_documents import verify_engine_match
    from orchestra_fixtures import engine_result
    a = engine_result(engine="labs")
    b = engine_result(engine="paper_orchestra_adapted")
    result = verify_engine_match(a, b)
    assert result["matched_engine_study_verified"] is True
    assert result["controlled_ablation_verified"] is False
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_documents.py python-app/tests/test_engine_comparison.py -q`.** Expected FAIL: missing normalizer/matcher.
- [x] **Step 3: Implement bounded extraction and matcher.** PDF caps: 64 pages, 2 MiB extracted text, 16 million pixels per rendered page. Report unsupported TeX macros and unassessed visuals as coverage gaps, not validated claims. Require equal selected bytes/grants, frozen source identity/text/scope, venue/style, actual writer/reflection models/settings, common review/extractor/resource condition and shared host provenance; declared engine/adaptation/worker dependencies are the treatment. Do not use target word counts or model aliases as equivalence.
  Reuse `benchmarks.labs.comparison.resource_match(left_usage: dict, right_usage: dict) -> dict`; normalized `production_usage` uses Release 1 `RunBudget.snapshot()` keys including nullable `actual_tokens` and `usage_complete`, not reserved tokens as actual consumption.
- [x] **Step 4: Implement cross-engine packets/CLI import.** Use fresh same-profile `A.pdf`/`B.pdf`, common `A.review.txt`/`B.review.txt`, anchored review JSON and per-draft evidence registries. Original exact source files have separate `.md`/`.tex` names; private mappings stay outside reviewer packet. Failed/unavailable safe compilation or extraction blocks matched certification. Descriptive source review is explicit and keeps all mismatch/coverage findings.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_research_documents.py python-app/tests/test_engine_comparison.py python-app/tests/test_benchmark_comparison.py -q`.** Expected all PASS; v1/native Markdown controlled ablations remain supported and no extracted-text judgment certifies unassessed diagrams.
- [ ] **Step 6: Commit Task 5 files:** `git add python-app/core/research_documents.py python-app/benchmarks/labs/comparison.py python-app/benchmarks/labs/benchmark.py python-app/tests/test_research_documents.py python-app/tests/test_engine_comparison.py`, then `git commit -m "feat: add format-bound matched research engine review"`.

### Task 6: Ship minimum desktop setup/selection/cancellation controls

**Files:** Create `python-app/core/orchestra_ui.py`, `python-app/tests/test_orchestra_ui.py`; modify `python-app/core/workers.py`, `python-app/core/ui_main.py`, `python-app/build_exe.ps1`, `python-app/README.md`.

**Interfaces:** Produce `OrchestraControls(parent=None)` with `engineSelected`, `setupRequested`, `cancelRequested` signals, `.set_diagnostic(record: dict) -> None`, `.set_job(record: dict) -> None`; `ResearchEngineWorker(request: dict, api_key: str, stop_flag: dict)` with `progress`, `done` signals, consuming Task 1 dispatch. Object names: `labsEngine`, `labsOrchestraSetup`, `labsOrchestraStop`, `labsOpenEngineArtifact`.

- [x] **Step 1: Write offscreen tests using a local QApplication fixture.** Cover unavailable Docker, no paid/direct-provider options, consent denial, no requests/installation on selection, worker Stop and opening exact engine-owned artifact paths.

```python
def test_engine_selection_never_exposes_direct_provider_mode(qapp):
    from core.orchestra_ui import OrchestraControls
    from PySide6.QtWidgets import QComboBox
    panel = OrchestraControls()
    combo = panel.findChild(QComboBox, "labsEngine")
    assert [combo.itemData(i) for i in range(combo.count())] == ["labs", "paper_orchestra_adapted"]
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_orchestra_ui.py -q`.** Expected FAIL: missing controls/worker.
- [x] **Step 3: Implement additive controls/worker wiring.** Default Labs; keep unavailable external actions disabled with concrete setup/model-capability findings. Explicit setup confirmation is separate from experiment/provider-sharing consent. Preserve cancellation/partial artifacts and show adapted engine identity/audit limits. Pack only small host-side assets/tools in the app as needed; never bundle the full upstream environment by default.
- [x] **Step 4: Run `python -m pytest python-app/tests -q` and offline documentation/link checks.** Expected all PASS without actual worker installation or model requests. Real free-model smoke evaluation needs separate explicit authorization, available quota and prepared image.
- [ ] **Step 5: Commit Task 6 files:** `git add python-app/core/orchestra_ui.py python-app/core/workers.py python-app/core/ui_main.py python-app/build_exe.ps1 python-app/tests/test_orchestra_ui.py python-app/README.md`, then `git commit -m "feat: expose optional free-only PaperOrchestra controls"`.

## Self-review and handoff

- [x] Spec coverage: free-only engines, consented staging, broker, adaptation, isolation, document comparison and minimum UI map to Tasks 1–6.
- [x] Step scan: exact request/result/protocol fields and APIs; no direct upstream paid-provider path or hidden live setup.
- [x] Type consistency: Crew per-instance pools, Release 1 budget/provenance, Release 2 grants/registry and Release 3 runtime/tables are consumed unchanged.
- [x] Review Focus: direct SDK escape, concurrent replies, false success, unavailable worker and mismatched formats have tests.
- [x] Proportion: boundary replacements are specified; upstream algorithms are not reproduced as a new implementation in the plan.
- [x] Execution authorized by the user’s implementation request; direct execution used without delegation.

Upstream-native benchmark claims, autonomous plotting code, paid provider credentials and automatic installation are excluded. This release proves adapted integration contracts, not superiority over the upstream research framework.

## Final implementation verification — finished 2026-11-21

All product tasks in this phase are implemented in the preserved current working
tree. Cross-phase final verification: **853 passed, 2 skipped, 18 subtests passed**.
See [implementation progress](2026-11-21-implementation-progress.md) for this
phase’s milestone results and the final scope. Commit steps remain deferred for
the mixed user baseline. Unchecked initial-red history steps indicate evidence
that was not captured, not pending product changes. No live provider evaluation,
runtime installation/build, container or TeX execution is claimed.
