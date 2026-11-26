# Labs Conference Authoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bind native conference drafts, tables, figures, review and exports to approved scientific evidence and explicit venue rules.

**Architecture:** Extend current manuscript planning and Markdown-to-LaTeX export with venue and contribution contracts. Render canonical numerical assets locally from approved observations. Introduce a reusable isolated-job runner for untrusted TeX compilation, which Release 4 will also use for external writing.

**Tech Stack:** Python 3.11+, PySide6, matplotlib, PyMuPDF, standard-library subprocess/hashlib/Decimal; explicitly prepared Docker runtime; pytest fake runtimes.

**Spec:** [Release 3](../specs/2026-11-19-labs-conference-authoring-design.md), [approved parent](../specs/2026-11-19-labs-expansion-design.md).

## Global Constraints

- Python 3.11 or newer; PySide6 desktop; Windows is the primary platform.
- Only OpenRouter `:free` models in the app's validated free catalog may be called, including every fallback and judge.
- No direct Gemini/OpenAI provider mode, paid model fallback or model-suffix rewriting.
- Imported logs must never be marked as locally executed merely to unlock Results sections.
- Human approvals are attributable records bound to exact artifacts; models cannot grant them.
- Never serialize credentials in project files, checkpoints, manifests, prompts or exported packages.
- Offline validation sends no model requests, installs no dependencies and executes no supplied code.
- Preserve Apache-2.0 notices when distributing adapted upstream code and record every adaptation.
- UI changes are additive, retain existing styling/components, and do not rebuild unrelated pages.
- Execution follows Releases 1–2 and their reviewed worktree/current-snapshot baseline precautions; no automatic image pull or live compilation during CI.

## Review Focus

- A familiar style file is not a verified page/submission policy — Task 1.
- Unsupported contribution/measurement IDs and rewritten canonical tables must not become accepted evidence — Task 2.
- Mixed units, artificial error bars and unbound supplied images must stay unresolved — Task 3.
- TeX, asset paths and worker cleanup must never reach host private files or shell execution — Task 4.
- A stale PDF or changed asset must invalidate compilation and human approval — Tasks 5–6.

---

## File structure

New tests explicitly import pytest, `sys`, `Path` and used standard-library helpers, and prepend `Path(__file__).resolve().parents[1]` to `sys.path` before app imports. UI test modules create the local offscreen QApplication fixture; all compiler/container responses are injected fakes unless separately authorized.

- `core/venue_profiles.py`: verified style identity and explicitly known/unknown conference policy.
- `core/manuscript_contract.py`: contribution/section bindings, canonical table assets and numeric findings.
- `core/research_figures.py`: fixed plot recipes and lineage checks.
- `core/isolated_jobs.py`: bounded container specifications, process lifecycle and allowlisted artifact collection.
- `tools/research_worker/runner.py`, `tools/research_worker/Dockerfile`, `tools/research_worker/requirements.lock`, `tools/research_worker/build_runtime.py`: explicit reproducible compile-runtime setup and keyless worker entrypoint.
- `core/research_export.py`: safe compilation/publication envelopes and bound human approval.
- Existing `crew_manuscript.py`, `crew_deep.py`, `crew_revision.py`, `crew_results.py`, `crew_latex.py`, `crew_state.py`, `ui_main.py`: focused integration.

### Task 1: Resolve pinned venue profiles before planning

**Files:** Create `python-app/core/venue_profiles.py`, `python-app/assets/latex/venue_profiles.json`, `python-app/tests/test_venue_profiles.py`; modify `python-app/core/crew_manuscript.py` planning entrypoint and `python-app/core/crew_state.py` project bindings.

**Interfaces:** Produce `resolve_profile(profile_id: str) -> dict`, `profile_sha256(profile: dict) -> str`. Profiles are `cvpr-2027-review` → `template:"cvpr"` and `iclr-2026-review` → `template:"iclr"`, bound to existing `assets/latex/sources.json`; `generic` has no conference compliance. Initial page rules are null and `rules_status:"rules_unverified"` unless authentic rules are independently added with sources/hashes.

- [x] **Step 1: Write missing-profile/style-drift/unknown-rule tests.** Resolve via package asset paths as current `crew_latex.py` does, including frozen `_MEIPASS` tests.

```python
def test_style_presence_does_not_certify_submission_rules():
    from core.venue_profiles import resolve_profile
    p = resolve_profile("cvpr-2027-review")
    assert p["template"] == "cvpr"
    assert p["page_rule"] is None
    assert p["rules_status"] == "rules_unverified"
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_venue_profiles.py -q`.** Expected FAIL: missing profile module/assets.
- [x] **Step 3: Implement profile resolution/identity and planning bindings.** Verify existing style hashes; reject unknown profiles before a model call. Persist profile identity in manuscript/checkpoint/export contracts. Venue changes invalidate the plan/export/review descendants, not raw observation receipts. Default legacy planning remains unchanged when no profile is selected.
- [x] **Step 4: Run `python -m pytest python-app/tests/test_venue_profiles.py python-app/tests/test_conference_latex.py python-app/tests/test_orchestra_writing.py -q`.** Expected all PASS; no live rules lookup, compilation or provider request.
- [ ] **Step 5: Commit Task 1 files:** `git add python-app/core/venue_profiles.py python-app/assets/latex/venue_profiles.json python-app/tests/test_venue_profiles.py python-app/core/crew_manuscript.py python-app/core/crew_state.py`, then `git commit -m "feat: resolve pinned venue profiles before manuscript planning"`.

### Task 2: Bind contributions, sections and canonical results tables

**Files:** Create `python-app/core/manuscript_contract.py`, `python-app/tests/test_manuscript_contract.py`; modify `python-app/core/crew_manuscript.py`, `python-app/core/crew_deep.py`, `python-app/core/crew_revision.py`, `python-app/core/crew_results.py`.

**Interfaces:** Produce `validate_contributions(entries: list[dict], source_ids: set[str], observation_ids: set[str]) -> dict`, `bind_sections(outline: dict, contributions: dict, registry: dict, approval: dict, venue: dict) -> dict`, `canonical_tables(registry: dict, approval: dict) -> dict[str, str]`, `replace_bound_tables(document: str, tables: dict[str, str]) -> str`, `check_numeric_bindings(document: str, registry: dict, contract: dict) -> dict`. Markdown placeholders use exact `<!-- labs-table:<id> -->` lines; table IDs and referenced measurements live in section contracts.

- [x] **Step 1: Write unbound IDs, exact table replacement, abstract-last and numeric/caption finding tests.** Use Release 2's synthetic observation/registry/approval helpers; no fabricated publication or novelty fixtures.

```python
def test_canonical_table_replaces_only_its_bound_placeholder():
    from core.manuscript_contract import replace_bound_tables
    table = "| Metric | Value |\n|---|---|\n| latency (s) | 0.125 |"
    text = replace_bound_tables("## Results\n\n<!-- labs-table:t1 -->", {"t1":table})
    assert table in text
    with pytest.raises(ValueError, match="table"):
        replace_bound_tables("<!-- labs-table:unknown -->", {"t1":table})
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_manuscript_contract.py -q`.** Expected FAIL: missing contract module.
- [x] **Step 3: Implement contribution/section/table contracts.** Contribution types are `published_synthesis|empirical|hypothesis`; exact support IDs and limitations are mandatory for accepted empirical/source contributions. Use Release 2 `render_observations` for canonical Markdown tables with explicit rounding policy and full-precision backing. Unknown/duplicate placeholders, unbound numeric tables and model rewrites produce blocking issues, not accepted substitutes.
- [x] **Step 4: Wire native planning, writing and every revision boundary.** Feed only shared approved observations/source facts; bind requested sections to IDs/venue, preserve abstract-after-body behavior and restore canonical tables after generation/refinement. Numeric/caption validation records detected/checked/unresolved counts and scope; unknown derivations cannot be declared supported. Do not claim that heuristic claim detection is exhaustive scientific verification.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_manuscript_contract.py python-app/tests/test_writing_evidence.py python-app/tests/test_refinement_selection.py -q`.** Expected PASS for table drift, swapped observation labels, scoped revision preservation and normal source-based numeric facts.
- [ ] **Step 6: Commit Task 2 files:** `git add python-app/core/manuscript_contract.py python-app/core/crew_manuscript.py python-app/core/crew_deep.py python-app/core/crew_revision.py python-app/core/crew_results.py python-app/tests/test_manuscript_contract.py`, then `git commit -m "feat: bind manuscript claims and canonical results tables"`.

### Task 3: Render reproducible plots and distinguish supplied illustrations

**Files:** Create `python-app/core/research_figures.py`, `python-app/tests/test_research_figures.py`; extend `python-app/core/manuscript_contract.py` figure bindings.

**Interfaces:** Produce `render_plot(registry: dict, approval: dict, recipe: dict, output: Path) -> dict`, `validate_figure(record: dict, registry: dict, base: Path) -> dict`, `register_supplied_figure(material: dict, inventory: dict) -> dict`. Recipes are `bar|line` with explicit observation IDs, x/y labels/units and no executable expressions. Figure records bind input IDs/hashes, recipe/version, filters/rounding/uncertainty policy, file hash and lineage status.

- [x] **Step 1: Write plot-lineage, stale-path, mixed-unit and uncertainty tests.** Use matplotlib's noninteractive backend; files are local synthetic plots, not model-generated illustrations.

```python
def test_supplied_figure_without_data_is_not_verified():
    from core.research_figures import register_supplied_figure
    record = register_supplied_figure({"id":"figure-1","role":"figure"},
        {"materials":[{"id":"figure-1","sha256":"image-hash","snapshot":"inputs/figure.png"}]})
    assert record["lineage_status"] == "unverified_supplied"
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_figures.py -q`.** Expected FAIL: missing figure APIs.
- [x] **Step 3: Implement fixed recipes and lineage checks.** No user/model Python execution. Reject unapproved IDs, incompatible units/conditions for declared comparisons, unsupported filters and fabricated error bars. Encode output PNG/sidecar hashes; retain originals for supplied illustrations and label missing data. Reuse sharing grants for provider/export use; local plot rendering does not grant those permissions or enable experiments.
- [x] **Step 4: Run `python -m pytest python-app/tests/test_research_figures.py python-app/tests/test_manuscript_contract.py -q`.** Expected all PASS, including modified data/output hashes, traversing/linked files, null failed values and caption conditions.
- [ ] **Step 5: Commit Task 3 files:** `git add python-app/core/research_figures.py python-app/core/manuscript_contract.py python-app/tests/test_research_figures.py`, then `git commit -m "feat: render data-bound research plots"`.

### Task 4: Add explicit isolated compilation runtime and bounded jobs

**Files:** Create `python-app/core/isolated_jobs.py`, `python-app/tools/research_worker/runner.py`, `python-app/tools/research_worker/Dockerfile`, `python-app/tools/research_worker/requirements.lock`, `python-app/tools/research_worker/build_runtime.py`, `python-app/tests/test_isolated_research_jobs.py`.

**Interfaces:** Produce `validate_job_spec(spec: dict) -> dict`, `docker_argv(spec: dict) -> list[str]`, `run_isolated(spec: dict, *, on_message: Callable[[dict], dict | None] | None = None, should_stop: Callable[[], bool] | None = None) -> dict`, `runtime_diagnostic(image_digest: str) -> dict`. Runtime manifests bind tool/dependency lock/image digest; no unpinned `latest` image. `on_message` supports Release 4's keyless stdin/stdout JSONL broker without granting container networking.

- [x] **Step 1: Write fake-subprocess tests for missing runtime, unsafe mounts, cancellation, stale outputs and limits.** No Docker invocation/image build/pull belongs in ordinary tests.

```python
def test_worker_has_no_network_or_host_credentials(tmp_path):
    from core.isolated_jobs import docker_argv
    root = tmp_path / "job-1"
    (root/"inputs").mkdir(parents=True)
    (root/"outputs").mkdir()
    spec = {"schema":1,"image_digest":"sha256:"+"0"*64,"kind":"compile",
        "job_id":"job-1","job_root":str(root),"input_stage":str(root/"inputs"),
        "output_stage":str(root/"outputs"),"timeout_seconds":180}
    argv = docker_argv(spec)
    assert "--network=none" in argv
    assert "--read-only" in argv
    assert not any("docker.sock" in a or "API_KEY" in a for a in argv)
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_isolated_research_jobs.py -q`.** Expected FAIL: missing isolated runtime.
- [x] **Step 3: Implement bounded job specification/lifecycle.** Builder defaults: 2 CPUs, 1 GiB memory, 128 PIDs, 128 MiB tmpfs, 64 MiB output limit, 2 MiB log limit and 3-second termination grace. Use non-root, dropped capabilities/no-new-privileges, read-only allowlisted input staging, fresh job-owned outputs, network none and no inherited provider variables. No shell-string commands. Collect only regular, contained manifest-listed artifacts; reject links/traversal/over-limit output and preserve partial failure manifests.
- [x] **Step 4: Implement explicit runtime build/diagnostic tooling and worker compile entrypoint.** Resolve a pinned Linux image/dependency lock with exact versions/digests during separately authorized setup and fail closed if verification fails; never embed guessed digests. Construct a fresh allowlisted build context of runtime scripts, locks, templates and license files, not the whole project/home or any `.env`. TeX commands are fixed, no shell escape, templates are local/pinned, and invalid return codes/logs do not yield success. Build/install actions are opt-in, never startup or CI behavior. Protocol/log streams are separated.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_isolated_research_jobs.py -q`.** Expected PASS for process-tree cancellation, safe artifact collection, worker cleanup containment and no network/dependency installation on diagnostics failure.
- [ ] **Step 6: Commit Task 4 files:** `git add python-app/core/isolated_jobs.py python-app/tools/research_worker python-app/tests/test_isolated_research_jobs.py`, then `git commit -m "feat: add bounded isolated research compilation jobs"`.

### Task 5: Validate fresh conference compilation and publishable packages

**Files:** Create `python-app/core/research_export.py`, `python-app/tests/test_research_export.py`; modify `python-app/core/crew_latex.py:compile_project/package_project`, `python-app/tests/test_conference_latex.py`.

**Interfaces:** Produce `compile_request(project: Path, profile: dict, image_digest: str) -> dict`, `compile_draft(project: Path, profile: dict, image_digest: str, *, runner: Callable[[dict], dict] | None = None) -> dict`, `publication_manifest(project: Path, validation: dict, *, grants: dict, recipient: str) -> dict`, `approve_submission(package_manifest: dict, *, reviewer: str, approved_at: str) -> dict`. `compile_draft` defaults to Task 4 isolation; missing runtime returns an explicit unavailable result, never unsafe host fallback.

- [x] **Step 1: Write fake-compiler/package tests.** Include stale existing PDF, wrong hash, citation/log errors, overfull findings, unknown versus verified page policy, leaked runtime/raw private files and revoked public grants.

```python
def test_existing_pdf_does_not_turn_failed_compilation_into_success(tmp_path):
    from core.research_export import compile_draft
    from core.crew_latex import export_project
    from core.venue_profiles import resolve_profile
    export_project("# Draft\n\n## Abstract\n\nA limited research draft.", [], tmp_path, template="cvpr")
    (tmp_path/"main.pdf").write_bytes(b"stale")
    result = compile_draft(tmp_path, resolve_profile("cvpr-2027-review"), "sha256:"+"0"*64,
        runner=lambda spec:{"status":"failed","returncode":1,"artifacts":[]})
    assert result["status"] != "compiled"
    assert result.get("pdf") is None
```

- [x] **Step 2: Run `python -m pytest python-app/tests/test_research_export.py -q`.** Expected FAIL: missing export envelope.
- [x] **Step 3: Implement safe fresh compilation and package contracts.** Stage only verified generated manuscript/bibliography/styles/consented figures, not entire source folders. Require fresh output hashes, successful process/log/assets and page extraction; unverified rules stay `rules_unverified`. Apply authentic body/reference page accounting only when a verified rule exists. Public packages and private review packages are distinct allowlists and grant scopes.
- [x] **Step 4: Route project-mode and existing untrusted `crew_latex.compile_project` calls through safe isolation.** Keep source export usable without Docker; mark unavailable compilation explicitly. Update fake compiler tests for the safe runner. Bind human approval to final package hash, profile and all asset hashes; changes invalidate it and there is no automatic conference submission.
- [x] **Step 5: Run `python -m pytest python-app/tests/test_research_export.py python-app/tests/test_conference_latex.py python-app/tests/test_isolated_research_jobs.py -q`.** Expected all PASS without real TeX/process/container execution.
- [ ] **Step 6: Commit Task 5 files:** `git add python-app/core/research_export.py python-app/core/crew_latex.py python-app/tests/test_research_export.py python-app/tests/test_conference_latex.py`, then `git commit -m "feat: verify isolated conference drafts and publication packages"`.

### Task 6: Connect venue, plot, revision and publication actions to Labs

**Files:** Create `python-app/core/research_authoring_ui.py`, `python-app/tests/test_conference_authoring_ui.py`; modify `python-app/core/ui_main.py:Labs setup/export/review`, `python-app/core/workers.py`, `python-app/core/crew_state.py`, `python-app/core/crew_refinement.py`, `python-app/README.md`.

**Interfaces:** Add `ConferenceAuthoringPanel(on_plot: Callable[[], None], on_compile: Callable[[], None], parent=None)` with `.set_status(record: dict) -> None` in `core/research_authoring_ui.py`, and `ResearchExportWorker(project: Path, profile: dict, image_digest: str, stop_flag: dict)` with `progress`, `done` signals in `core/workers.py`. Pass profile IDs through project state; consume Task 5 export functions and Task 3 plot records without setting experiment permission. Extend checkpoints with venue/asset/contract identities, not execution grants.

- [ ] **Step 1: Write offscreen UI tests.** Define local QApplication fixture as in Release 2. Pin explicit compile/build actions, unavailable-runtime messages, `rules_unverified` display, denied export grants, preserved prior draft on worse revision and invalidated human approval after asset/venue change.

```python
def test_plot_action_does_not_enable_new_experiments(qapp, monkeypatch):
    from core import storage
    from core.research_authoring_ui import ConferenceAuthoringPanel
    from PySide6.QtWidgets import QPushButton
    storage.set_setting("crew_run_experiments", False)
    calls = []
    panel = ConferenceAuthoringPanel(lambda:calls.append("plot"), lambda:None)
    panel.findChild(QPushButton, "labsRenderPlot").click()
    assert calls == ["plot"]
    assert storage.get_setting("crew_run_experiments", False) is False
```

- [ ] **Step 2: Run `python -m pytest python-app/tests/test_conference_authoring_ui.py -q`.** Expected FAIL: the authoring component/actions do not yet exist.
- [x] **Step 3: Implement additive venue/plot/compile/publication actions and state bindings.** Exact action object names: `labsVenueProfile`, `labsRenderPlot`, `labsCompileDraft`, `labsExportManuscript`, `labsApproveSubmission`. Keep existing sources/Markdown export usable, separate private findings from public package content, and never auto-build a runtime on selection.
- [x] **Step 4: Run `python -m pytest python-app/tests -q` and offline documentation/link checks.** Expected all PASS. A real prepared-image compilation smoke check requires separate user authorization and is not implied by green fake-runtime tests.
- [ ] **Step 5: Commit Task 6 files:** `git add python-app/core/research_authoring_ui.py python-app/core/ui_main.py python-app/core/workers.py python-app/core/crew_state.py python-app/core/crew_refinement.py python-app/tests/test_conference_authoring_ui.py python-app/README.md`, then `git commit -m "feat: expose evidence-bound conference authoring actions"`.

## Self-review and handoff

- [x] Spec coverage: profiles, contributions, canonical assets, safe compilation, revisions and publication map to Tasks 1–6.
- [x] Step scan: exact modules/functions/state values and test obligations; no unapproved live setup.
- [x] Type consistency: registry/approval/grants from Release 2; runtime and export envelopes are defined for Release 4.
- [x] Review Focus: unknown rules, invented IDs/assets, unsafe processes and stale approvals have tests.
- [x] Proportion: recipe/lifecycle decisions are specified without implementing renderer/compiler bodies in the plan.
- [x] Execution authorized by the user’s implementation request; direct execution used without delegation.

General generated plotting code, new venue policy research and external writing algorithms remain outside this release. The reusable runtime is infrastructure for explicit safe compilation, not blanket execution permission.

## Final implementation verification — finished 2026-11-21

All product tasks in this phase are implemented in the preserved current working
tree. Cross-phase final verification: **853 passed, 2 skipped, 18 subtests passed**.
See [implementation progress](2026-11-21-implementation-progress.md) for this
phase’s milestone results and the final scope. Commit steps remain deferred for
the mixed user baseline. Unchecked initial-red history steps indicate evidence
that was not captured, not pending product changes. No live provider evaluation,
runtime installation/build, container or TeX execution is claimed.
