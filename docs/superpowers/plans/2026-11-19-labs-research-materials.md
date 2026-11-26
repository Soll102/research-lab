# Labs Research Materials Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import, validate and approve research material and write papers from existing results without claiming new execution.

**Architecture:** Add optional project/inventory/registry/sharing records around the existing workspace and Crew DAG. Keep full local records separate from the consent-filtered provider view. Deliver a minimal native import/approval UI in this release, before the later quality dashboard.

**Tech Stack:** Python 3.11+, PySide6, pytest, Decimal/csv/json/hashlib; Release 1 transport and provenance helpers.

**Spec:** [Release 2](../specs/2026-11-19-labs-research-materials-design.md), [approved parent](../specs/2026-11-19-labs-expansion-design.md).

## Global Constraints

- Python 3.11 or newer; PySide6 desktop; Windows is the primary platform.
- Only OpenRouter `:free` models in the app's validated free catalog may be called, including every fallback and judge.
- No direct Gemini/OpenAI provider mode, paid model fallback or model-suffix rewriting.
- Imported logs must never be marked as locally executed merely to unlock Results sections.
- Existing saved inputs remain subject to the 2 MiB per-file and 8-attachment limits.
- Registry limit: 1,000 imported observations; IDs are unique lowercase kebab-case, 1–64 characters.
- Offline validation sends no model requests, installs no dependencies and executes no supplied code.
- Human approvals are attributable records bound to exact artifacts; models cannot grant them.
- Never serialize credentials in project files, checkpoints, manifests, prompts or exported packages.
- Keep existing report/survey workflows; article prose is English, input notes may use other languages.
- Execute only after Release 1 and plan review, using its user-approved current-working-snapshot baseline and worktree precautions.

## Review Focus

- Invalid encodings, linked files and oversized figures must fail before sharing or parsing — Task 1.
- Failed/excluded trials can have no value, but cannot disappear from approved trial context — Tasks 2–3.
- Zero denominators, duplicate seeds and unknown units are not valid precision or independent repetitions — Task 2.
- Local-only data can leak through summaries/ledger/context even when its raw attachment is filtered — Task 3.
- Old checkpoints and changed approvals must not falsely unlock imported Results or restore execution permission — Task 5.

---

## File structure and records

New tests explicitly import pytest, `sys`, `Path` and used standard-library helpers, and prepend `Path(__file__).resolve().parents[1]` to `sys.path` before importing the app/helper modules. Each UI test module defines the local offscreen QApplication fixture; no ambient key/application is required.

- `core/research_project.py`: schema and immutable typed snapshots.
- `core/research_import.py`: explicit-format and CSV-mapping imports with precise locations.
- `core/research_results.py`: registry validation, trial context, observation approval and deterministic tables.
- `core/research_sharing.py`: explicit grants/revocation and model-facing projections.
- `core/research_materials_ui.py`: minimal project/mode/import/validation/consent controls.
- Existing `workspace.py`, `workspace_ui.py`, `crew.py`, `crew_context.py`, `crew_evidence.py`, `crew_results.py`, `crew_graph.py`, `crew_state.py`, `workers.py`, `ui_main.py`: narrow integration boundaries.
- `tests/research_fixtures.py`: `observation(**overrides) -> dict` and `project_fixture(base: Path) -> dict`; synthetic data helpers defined in Task 2 and reused by later release tests.

JSON records use `schema: 1`. An observation includes `id`, `experiment_id`, `run_id`, `method`, `dataset`, `split`, `metric`, `value`, `unit`, `direction`, `conditions`, `trial_status`, `reason`, `aggregation`, and `binding`. `binding` includes material ID/hash and JSON pointer/line/CSV row+column. Conditions use the spec's hardware/software/model/precision/batch/context/seed fields; missing values remain null with issues. Values are decimal strings or null for failed/excluded trials only.

### Task 1: Validate and freeze optional research projects

**Files:** Create `python-app/core/research_project.py`, `python-app/tests/test_research_project.py`; modify `python-app/core/workspace.py:TEXT_EXT`; document `research_project.json` in `python-app/README.md`.

**Interfaces:** Produce `validate_project(data: dict) -> dict`, `load_project(base: Path, relative: str = "research_project.json") -> dict | None`, `freeze_materials(project: dict, base: Path, run: Path) -> dict`. Inventory entries bind `{id,role,path,snapshot,bytes,sha256}`. Reject invalid inputs with `ValueError`/`PermissionError`; no project file returns None for legacy behavior.

- [x] **Step 1: Write schema/path/limit tests.** Supported modes are `literature_synthesis|paper_from_existing_results|new_experiment`; roles are `idea|experiment_log|measurements|figure|reference`. Test BOM UTF-8, malformed encoding, drive/ADS paths, symlinks, duplicate IDs, 9 materials, >2 MiB inputs and unsupported binary files.

```python
def test_project_cannot_escape_workspace(tmp_path):
    from core.research_project import validate_project, freeze_materials
    with pytest.raises(PermissionError):
        p = validate_project({"schema":1, "project_id":"example", "question":"Compare",
            "mode":"paper_from_existing_results", "materials":[
                {"id":"log-1","role":"experiment_log","path":"../private.csv"}]})
        freeze_materials(p, tmp_path, tmp_path / "runs/r1")
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_project.py -q`.** Expected FAIL: new project module missing.
- [x] **Step 3: Implement the three declared project functions.** Validate exact schema/IDs/modes and explicit format metadata; use workspace jailing and atomic writes. Freeze original bytes, never re-encode structured input to generate its input hash. Add `.jsonl` text support. Figures permit PNG/JPEG/PDF only and have the same 2 MiB cap; no raw figure decoding/model request during import.
- [x] **Step 4: Run `python -m pytest python-app/tests/test_research_project.py python-app/tests/test_sandbox_files.py python-app/tests/test_long_run.py -q`.** Expected all PASS; failures leave prior project/run files unchanged and legacy attachments still work.
- [ ] **Step 5: Commit Task 1 files:** `git add python-app/core/research_project.py python-app/core/workspace.py python-app/tests/test_research_project.py python-app/README.md`, then `git commit -m "feat: add frozen typed research project inputs"`.

### Task 2: Import exact structured observations and validate numerics

**Files:** Create `python-app/core/research_import.py`, `python-app/core/research_results.py`, `python-app/tests/research_fixtures.py`, `python-app/tests/test_research_import.py`, `python-app/tests/test_research_results.py`.

**Interfaces:** Produce `import_observations(material: dict, snapshot: Path, mapping: dict | None = None) -> dict` returning `{schema,observations,issues}`; `validate_registry(observations: list[dict]) -> dict` returning `{schema,observations,issues,sha256}`; `render_observations(registry: dict, selected_ids: list[str]) -> str`. CSV mappings use per-field `{"column":"name"}` or `{"literal":value}` entries; arbitrary expressions are forbidden. JSON uses an `observations` list; JSONL uses one observation object per nonblank line.

- [x] **Step 1: Write format/decimal/count-ratio tests and reusable synthetic fixtures.** Define `observation` with a succeeded latency observation value `"0.125"`, unit `"s"`, direction `"lower"`, explicit experiment/run IDs and synthetic hardware; override fields for adverse cases. Define `project_fixture` with one idea and JSONL material under the supplied base.

```python
def test_zero_denominator_is_not_zero_percent():
    from research_fixtures import observation
    from core.research_results import validate_registry
    r = validate_registry([observation(aggregation="count_ratio", numerator=0,
        denominator=0, value="0", unit="percent")])
    assert any(i["code"] == "undefined_ratio" and i["severity"] == "error" for i in r["issues"])
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_import.py python-app/tests/test_research_results.py -q`.** Expected FAIL: missing importer/validator.
- [x] **Step 3: Implement explicit CSV/JSON/JSONL imports.** Preserve number tokens via Decimal parsing, canonical value strings and original source locations; retain narrative logs as reported unstructured entries rather than inventing checked observations. Enforce 1,000 rows, unique IDs and required field types. Missing CSV mappings and invalid encodings produce issues, never guessed metrics.
- [x] **Step 4: Implement registry validation and deterministic rendering.** Reject nonfinite/boolean numbers, duplicate IDs and invalid count-ratio integers; use exact percentage tolerance 0.01 percentage points. Failed/excluded trials may have null values and require reasons. Flag `duplicate_trial`, `missing_units`, `missing_conditions` and unestablished uncertainty; do not automatically average repetitions or fabricate error bars. Numeric table rendering preserves units/precision and includes adverse statuses.
- [x] **Step 5: Run the Task 2 test command again.** Expected PASS for malformed JSONL, exact line/column bindings, decimal precision, negative values, 1,001 observations, null failed trials, unknown hardware and duplicated seeds. Legacy domain-specific verification remains untouched.
- [ ] **Step 6: Commit Task 2 files:** `git add python-app/core/research_import.py python-app/core/research_results.py python-app/tests/research_fixtures.py python-app/tests/test_research_import.py python-app/tests/test_research_results.py`, then `git commit -m "feat: validate source-bound research observations"`.

### Task 3: Bind approvals, adverse context and sharing grants

**Files:** Modify `python-app/core/research_results.py`; create `python-app/core/research_sharing.py`, `python-app/tests/test_research_sharing.py`; extend `python-app/tests/test_research_results.py`.

**Interfaces:** Produce `approve_registry(registry: dict, selected_ids: list[str], *, reviewer: str, approved_at: str, inventory_sha256: str) -> dict`; `grant(store: dict, artifact: dict, scope: str, recipient: str, *, reviewer: str, granted_at: str, allow_run_derivations: bool = False) -> dict`; `revoke(store: dict, grant_id: str, *, revoked_at: str) -> dict`; `require_grant(store: dict, artifact_sha256: str, scope: str, recipient: str) -> None`; `provider_projection(project: dict, inventory: dict, registry: dict, approval: dict, grants: dict, *, recipient: str) -> dict`. `store` has `{schema,grants,revocations}`; grants bind exact hashes and separate `provider|human_review|public_export` scopes.
Also produce `register_generated(store: dict, artifact: dict, ancestor_hashes: list[str], *, run_grant_id: str) -> dict` for subsequent model context. It only grants a new generated artifact when an explicit active `allow_run_derivations` grant and authorized ancestor bindings permit that recipient/scope; otherwise it remains local-only.

- [x] **Step 1: Write approval/adverse-context and grant tests.** A blocked-corruption registry cannot be approved. Selecting successful observations includes all supplied group trial IDs/status/reasons in `trial_context`, without unapproved numeric values. Test derived-only grants, recipient distinction, revoked grants and a private canary present only in local raw material.

```python
def test_approval_includes_supplied_failed_trials():
    from research_fixtures import observation
    from core.research_results import validate_registry, approve_registry
    r = validate_registry([observation(id="ok"), observation(id="failed", value=None,
        trial_status="failed", reason="timeout")])
    a = approve_registry(r, ["ok"], reviewer="Researcher", approved_at="2026-11-19T00:00:00Z", inventory_sha256="frozen")
    assert a["trial_context"][0]["failed_ids"] == ["failed"]
```

- [ ] **Step 2: Run `python -m pytest python-app/tests/test_research_results.py python-app/tests/test_research_sharing.py -q`.** Expected FAIL: missing approval/grant APIs.
- [x] **Step 3: Implement hash-bound approval and sharing functions, including `register_generated`.** Approval binds registry/inventory/selected IDs and full supplied adverse context. Derived artifacts have no default grants. Permit separately recorded derived-only sharing; permit later in-run generated context only through an explicit `allow_run_derivations` grant whose ancestors are authorized for that recipient. Preserve revocation/history; previously sent data cannot be recalled. Tests distinguish allowed in-run continuity from a revoked grant or a mixed authorized/private ancestor set.
- [x] **Step 4: Implement `provider_projection`.** Build an allowlisted view of authorized idea/evidence/observations/adverse context; do not perform substring redaction of raw assembled prompts. Required unapproved/unshared adverse context blocks dependent empirical conclusions. No grant implies no provider-sharing, including filenames/metadata that reveal denied materials.
- [x] **Step 5: Run the Task 3 test command again.** Expected all PASS for edited hashes, revoked queued publication, local-only raw inputs with explicitly shared derivatives, and no grant inheritance from observation approval.
- [ ] **Step 6: Commit Task 3 files:** `git add python-app/core/research_results.py python-app/core/research_sharing.py python-app/tests/test_research_results.py python-app/tests/test_research_sharing.py`, then `git commit -m "feat: bind research approval and sharing permissions"`.

### Task 4: Feed a consent-filtered existing-results mode into the DAG

**Files:** Modify `python-app/core/crew.py:__init__/_prepare_workspace_inputs/ask/stage8_report`, `python-app/core/crew_context.py:workspace_context/research_record`, `python-app/core/crew_evidence.py:build_sources`, `python-app/core/crew_results.py:packet/prompt`, `python-app/core/crew_graph.py:nodes_for_kind/node_manager/node_design/node_writer`; create `python-app/tests/test_existing_results_pipeline.py`.

**Interfaces:** Add optional `Crew(..., project_file: str | None = None, research_mode: str | None = None)`. Produce `Crew._prepare_research_project() -> None` and `node_imported_analysis(crew, ctx: dict) -> dict`. Consume Tasks 1–3 and Release 1 free policy. Store full `crew.results_registry` locally and distinct `crew.provider_view`; never set imported `crew.results["ran"]` true.

- [x] **Step 1: Write real-prompt-path integration tests.** Replace only provider HTTP/response adapters; run actual preparation, graph mode selection and writer request construction. Capture every request and assert private canaries are absent from attachments, measured packets, evidence quotes and generated memory.

```python
def test_import_mode_retains_measurements_without_execution(tmp_path, monkeypatch):
    from research_fixtures import project_fixture
    from core.crew import Crew
    project_fixture(tmp_path)  # import/preparation only; writing separately requires explicit approval/grants
    crew = Crew("Compare observations", "test-key", workspace_base=tmp_path,
        out_dir=tmp_path/"runs/r1", project_file="research_project.json",
        research_mode="paper_from_existing_results", run_experiments=False, allow_run=False)
    crew._prepare_research_project()
    assert not crew.results.get("ran", False)
    assert crew.results_registry["observations"][0]["value"] == "0.125"
```

- [ ] **Step 2: Run `python -m pytest python-app/tests/test_existing_results_pipeline.py -q`.** Expected FAIL: unsupported constructor/preparation.
- [x] **Step 3: Implement typed preparation and mode routing.** Freeze/parse/validate project inputs before model work; require bound approval/grants before empirical writing. Add imported analysis between synthesis and writer, with dependencies included in graph signature. Manager/design prompts describe supplied methods/results rather than new CPU execution or literature-only substitution. Legacy None mode preserves current DAG selection.
- [x] **Step 4: Implement consent-filtered model-facing fields/context.** In project mode, graph prompts, `MEASURED.prompt`, evidence sources and all automatic memory use `provider_view` and authorized generated artifacts. Reject unbound private context before transport; never fall back to legacy raw injection. Published and imported evidence retain distinct origin; `has_approved_results` replaces execution booleans only where drafting/analysis needs evidence.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_existing_results_pipeline.py python-app/tests/test_research_pipeline.py python-app/tests/test_writing_evidence.py -q`.** Expected all PASS, including consent revocation before send, negative results, no execution branch and legacy literature-only behavior.
- [ ] **Step 6: Commit only Task 4 integration files/test:** `git add python-app/core/crew.py python-app/core/crew_context.py python-app/core/crew_evidence.py python-app/core/crew_results.py python-app/core/crew_graph.py python-app/tests/test_existing_results_pipeline.py`, then `git commit -m "feat: draft papers from approved existing results"`.

### Task 5: Preserve project/approval semantics through resume

**Files:** Modify `python-app/core/crew_state.py:checkpoint/resume/retry_from`, `python-app/core/crew_protocol.py:readiness`, `python-app/benchmarks/labs/benchmark.py:assess/judge_result`; create `python-app/tests/test_research_project_resume.py`, extend judge contract tests.

**Interfaces:** Add checkpoint top-level `research_project` with mode, snapshot/inventory/registry/approval/grant paths and hashes; do not append mandatory new keys to legacy `OPTIONS`/`STATE`. Produce `validate_project_resume(run: Path, record: dict) -> dict | None` in `core/research_project.py`. Extend the judge bank with `materials` references built exclusively from approved/shared observations; findings of `kind: material_claim` require the matching reference/hash.

- [x] **Step 1: Write old-checkpoint, changed-snapshot/approval and material-judge tests.** Revoke sharing between pause and resume; check no provider request occurs. A correctly bound material finding is not reclassified as a published citation.

```python
def test_legacy_checkpoint_has_no_inferred_imported_approval(tmp_path):
    from core.research_project import validate_project_resume
    assert validate_project_resume(tmp_path, {"schema":1,"options":{},"state":{}}) is None
```

- [ ] **Step 2: Run `python -m pytest python-app/tests/test_research_project_resume.py -q`.** Expected FAIL: missing validator.
- [x] **Step 3: Implement additive checkpoint validation and quality states.** New-mode missing state/hash failures block resume before changing files. Preserve consumed production allowance, origins and adverse context; recheck sharing/execution permission. Invalidate affected writer/review/approval descendants on an explicit fresh attempt, preserving independent source evidence and old archives. Imported success never becomes execution success.
- [x] **Step 4: Extend rubric-3 material findings and prompts.** Resolve literal measurement/trial-context references from approved banks; reject wrong ID/value/hash and any private raw-data reference. Keep source/number correctness distinct from collection validity.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_research_project_resume.py python-app/tests/test_long_run.py python-app/tests/test_retry_from.py python-app/tests/test_benchmark_judge_contract.py -q`.** Expected all PASS for legacy recovery, typed-state corruption, stale grants and material provenance.
- [ ] **Step 6: Commit Task 5 files:** `git add python-app/core/research_project.py python-app/core/crew_state.py python-app/core/crew_protocol.py python-app/benchmarks/labs/benchmark.py python-app/tests/test_research_project_resume.py python-app/tests/test_benchmark_judge_contract.py`, then `git commit -m "feat: preserve imported-result provenance across recovery"`.

### Task 6: Ship minimal project import/consent/approval controls

**Files:** Create `python-app/core/research_materials_ui.py`, `python-app/tests/test_research_materials_ui.py`; modify `python-app/core/workspace_ui.py:WorkspacePanel`, `python-app/core/ui_main.py:Labs setup/start`, `python-app/core/workers.py:CrewWorker`, `python-app/README.md`.

**Interfaces:** Produce `ResearchMaterialsPanel(base: Path | None, parent=None)` with `projectChanged = Signal(object)`, `approvalChanged = Signal(object)`, `.load_project(relative: str) -> None`, `.validate_inputs() -> dict`, `.set_busy(busy: bool) -> None`. Extend `CrewWorker` with Task 4's project/mode arguments; existing callers/defaults remain valid.

- [x] **Step 1: Write offscreen UI tests for mode/role/mapping, explicit consent, observation approval and busy controls.** Include empty workspace, denied local-only sharing, filename filtering and an unavailable free-model capability message; no setup action makes an HTTP request.
  Define a local `qapp` fixture returning `QApplication.instance() or QApplication([])` with offscreen platform set before Qt import.

```python
def test_new_project_does_not_pregrant_provider_sharing(qapp, tmp_path):
    from core.research_materials_ui import ResearchMaterialsPanel
    panel = ResearchMaterialsPanel(tmp_path)
    assert panel.project_state["sharing"]["grants"] == []
```

- [ ] **Step 2: Run `python -m pytest python-app/tests/test_research_materials_ui.py -q`.** Expected FAIL: missing widget; use the local `qapp` fixture defined in Step 1.
- [x] **Step 3: Implement additive import/approval controls using existing Lato/Slate styles.** No new theme or page rewrite. Show roles/mappings, precise findings, approved selected values/adverse scope, and independent provider/human/public grants. Mode selection stays independent of execution checkbox; snapshots are immutable during active jobs.
- [x] **Step 4: Connect the panel to `WorkspacePanel`, `CrewWorker` and Labs start/resume.** Validation/approval is usable before Release 5. Block start on missing required grants/corruption with an actionable message; no model request or dependency installation occurs on selection.
- [x] **Step 5: Run `python -m pytest python-app/tests -q`.** Expected all PASS; verify documentation links and a fake-provider existing-results UI flow, without live writing.
- [ ] **Step 6: Commit Task 6 files:** `git add python-app/core/research_materials_ui.py python-app/core/workspace_ui.py python-app/core/ui_main.py python-app/core/workers.py python-app/tests/test_research_materials_ui.py python-app/README.md`, then `git commit -m "feat: expose research material validation and approval"`.

## Self-review and handoff

- [x] Spec coverage: typed inputs/limits, numeric registry, adverse context, consent, native writing, resume and minimal UI map to Tasks 1–6.
- [x] Step scan: concrete APIs/records and named assertions, no hidden LLM extraction or setup-only task.
- [x] Type consistency: registry/approval/projection and constructor fields are shared unchanged with later plans.
- [x] Review Focus: encoding, null failures, ratio/seed errors, derived leaks and legacy recovery have owners.
- [x] Proportion: exact interfaces and test obligations, not implementation transcripts.
- [x] Execution authorized by the user’s implementation request; direct execution used without delegation.

LLM narrative extraction, venue planning, graphical plot generation and external engines are not included here. This release is usable with structured observations and the existing native writer.

## Implementation verification — 2026-11-21

Tasks 1–6 are implemented with offline source, numeric, consent, real HTTP-adapter prompt-path, resume and native UI tests. Initial-red results were recorded for Tasks 1 (22 failures) and 2 (18 failures); initial-red runs for Tasks 3–6 were not captured and are not claimed. A full offline regression passed 735 tests, 18 subtests with 1 host symlink-creation skip; final retry-revocation change passed its 13 integration/resume tests. A final full regression is recorded in the progress log. No live requests, dependency installs, supplied-code execution, staging or Git commits were performed. Changed material/approval inputs require a fresh run, preserving prior immutable artifacts; in-run retry does not silently adopt new approvals.

## Final implementation verification — finished 2026-11-21

All product tasks in this phase are implemented in the preserved current working
tree. Cross-phase final verification: **853 passed, 2 skipped, 18 subtests passed**.
See [implementation progress](2026-11-21-implementation-progress.md) for this
phase’s milestone results and the final scope. Commit steps remain deferred for
the mixed user baseline. Unchecked initial-red history steps indicate evidence
that was not captured, not pending product changes. No live provider evaluation,
runtime installation/build, container or TeX execution is claimed.
