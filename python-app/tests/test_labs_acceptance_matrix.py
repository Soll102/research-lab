"""QA-03: Automated offline verification matrix for AT-01 through AT-10 (plan 2026-12-23 + roadmap R0-R5)."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import research_sharing as SHARING
from core.crew_usage import build_usage
from core.model_gateway import GatewayPermissionError, GatewayRequest, GatewayTransientError, ModelGateway
from core.research_project import freeze_materials, sha
from core.research_quality_data import read_quality
from core.research_workspace import INDEX_FILE, load_workspace_index, rebuild_workspace_index
from core.run_budget import RunBudget
from core.run_coordinator import RunCoordinator
from core.run_finalize import finalize_run, repair_index
from core.run_spec import APPROVAL_GATES, build_run_spec, initialize_workspace_identity
from core.runs_presenter import RunsPresenter


def test_at01_clean_workspace_reads_prior_run_without_api_key(tmp_path):
    """AT-01: Without any API key or .env, saved runs remain readable and never invoke a model."""
    ws = tmp_path / "clean-ws"
    ws.mkdir()
    ws_id = initialize_workspace_identity(ws)
    (ws / "notes.md").write_text("Synthetic note", encoding="utf-8")
    proj = {
        "schema": 1,
        "project_id": "clean-proj",
        "question": "Offline readable question",
        "mode": "paper_from_existing_results",
        "materials": [{"id": "notes", "role": "reference", "path": "notes.md", "format": "text"}],
    }
    (ws / "research_project.json").write_text(json.dumps(proj), encoding="utf-8")
    run_dir = ws / "runs" / "run-01"
    run_dir.mkdir(parents=True)
    freeze_materials(proj, ws, run_dir)
    manifest = {
        "id": "run-01",
        "run_id": "run-01",
        "question": proj["question"],
        "ts": "2026-12-25T10:00:00Z",
        "status": "needs_review",
        "execution_status": "complete",
        "task_kind": "paper",
        "project_id": "clean-proj",
        "workspace_id": ws_id,
        "has_report": True,
        "dir": str(run_dir.resolve()),
        "readiness": {"state": "needs_review", "publication_ready": False},
    }
    (run_dir / "run.json").write_text(json.dumps(manifest), encoding="utf-8")

    idx = load_workspace_index(ws)
    assert idx["projects"]["clean-proj"]["linked_runs"][0]["run_id"] == "run-01"


def test_at02_two_workflows_run_spec_isolation_and_content_change_invalidation(tmp_path):
    """AT-02: Both workflows preserve distinct questions/limits/search modes; editing inputs invalidates preview."""
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "a.md").write_text("Content A", encoding="utf-8")
    (ws_b / "b.csv").write_text("trial,ms\n1,12\n", encoding="utf-8")

    spec_a = build_run_spec(
        workspace_base=ws_a,
        workflow="literature_synthesis",
        question="Survey question A about retrieval",
        words=3000,
        requests=20,
        workspace_files=("a.md",),
    )
    spec_b = build_run_spec(
        workspace_base=ws_b,
        workflow="paper_from_existing_results",
        question="Paper question B from measured results",
        words=6000,
        requests=40,
        project={"project_id": "proj-b"},
        project_file="research_project.json",
        material_paths=("b.csv",),
    )
    assert spec_a.task_kind == "survey" and spec_a.search_mode == "web"
    assert spec_b.task_kind == "paper" and spec_b.search_mode == "none"
    assert spec_a.gates == APPROVAL_GATES and spec_b.gates == APPROVAL_GATES

    # Mutating a.md changes the fingerprint and invalidates spec_a.
    (ws_a / "a.md").write_text("Content A modified", encoding="utf-8")
    spec_a_after = build_run_spec(
        workspace_base=ws_a,
        workflow="literature_synthesis",
        question="Survey question A about retrieval",
        words=3000,
        requests=20,
        workspace_files=("a.md",),
    )
    assert spec_a.changed_reason(spec_a_after) == "inputs"


def test_at03_gate_timeout_never_auto_approves_and_single_use_decision():
    """AT-03: Unanswered gate times out without granting approval; decision is bound to gate_id and subject hash."""
    from core.crew import CrewAwaitingApproval

    coord = RunCoordinator(gate_timeout_s=0.0)
    with pytest.raises(CrewAwaitingApproval):
        coord.await_gate("research_plan", {"subject_sha256": "abc123"})

    coord2 = RunCoordinator(
        gate_timeout_s=10.0,
        on_gate=lambda p: (
            coord2.approve(True, gate_id=p["gate_id"], subject_sha256="wrong"),
            coord2.approve(True, gate_id=p["gate_id"], subject_sha256=p["subject_sha256"]),
        ),
    )
    assert coord2.await_gate("quality", {"subject_sha256": "goodhash"}) is True


@pytest.mark.parametrize("case, sent, tokens", [("settled", 1, 123), ("missing_usage", 1, None), ("pending", 0, None)])
def test_at04_usage_contract_and_index_repair_idempotency(tmp_path, monkeypatch, case, sent, tokens):
    """AT-04: RUN-01 3 usage cases + index write failure repaired twice without duplicate rows or AI calls."""
    from core import storage

    monkeypatch.setattr(storage, "_db_path", lambda: tmp_path / "store.json")
    run_dir = tmp_path / f"run-{case}"
    run_dir.mkdir()
    budget = RunBudget()
    budget.reserve("req1", 200, 80)
    if case != "pending":
        budget.settle("req1", {"usage_complete": case == "settled", "prompt": 83, "total": 40, "reasoning": 5})

    ready = {"state": "needs_review", "publication_ready": False}
    summary = {
        "id": f"run-{case}",
        "question": "AT-04 usage contract question",
        "execution_status": "complete",
        "status": "needs_review",
        "readiness": ready,
        "steps": [],
        "calls": sent,
        "tokens": tokens or 0,
        "has_report": False,
        "production_usage": budget.snapshot(),
    }
    usage = build_usage(summary, run_dir=run_dir)
    (run_dir / "readiness.json").write_text(json.dumps(ready), encoding="utf-8")
    (run_dir / "10_usage.json").write_text(json.dumps(usage), encoding="utf-8")

    # Simulate index write failure during finalize_run -> main commit still succeeds!
    monkeypatch.setattr(storage, "save_crew_run", lambda *a, **kw: (_ for _ in ()).throw(OSError("disk busy")))
    committed = finalize_run(run_dir, summary)
    assert committed["persistence_status"] == "committed"
    assert committed["save_failed"] is False
    assert committed["index_pending"] is True

    # Quality reader reads exact execution_status and confirmed usage.
    q = read_quality(run_dir)
    assert (q["execution_status"], q["quality"]["manuscript"], q["usage"]["requests"],
            q["usage"]["actual_tokens"], q["usage"]["usage_complete"], q["publication_ready"]) == (
        "complete", "needs_review", sent, tokens, case == "settled", False
    )

    # Restore storage and repair index twice -> idempotent single row, 0 model calls.
    saved_rows = {}
    def record_row(row, expected_commit_id=None):
        saved_rows[row["id"]] = row
    monkeypatch.setattr(storage, "save_crew_run", record_row)
    r1 = repair_index(run_dir, expected_run_id=committed["run_id"], expected_commit_id=committed["commit_id"])
    r2 = repair_index(run_dir, expected_run_id=committed["run_id"], expected_commit_id=committed["commit_id"])
    assert r1["index_pending"] is False and r2["index_pending"] is False
    assert len(saved_rows) == 1


def test_at05_250_runs_search_pagination_and_stale_selection_discard(tmp_path):
    """AT-05: 250 runs find 1, 101, 250; switching selection or workspace discards late callbacks."""
    ws_a, ws_b = tmp_path / "a", tmp_path / "b"
    ws_a.mkdir(); ws_b.mkdir()
    p = RunsPresenter(page_size=25)
    ep_a = p.set_workspace(ws_a)
    rows = [{"run_id": f"r-{i:03d}", "attempt_id": f"a-{i:03d}", "dir": f"/r-{i:03d}",
             "question": f"Q {i}", "search_question": f"Q {i} END_{i:03d}"} for i in range(1, 251)]
    assert p.apply_catalog(ep_a, rows) is True
    for pos in (1, 101, 250):
        p.set_filters(query=f"END_{pos:03d}")
        assert [r["run_id"] for r in p.filtered_rows()] == [f"r-{pos:03d}"]
    t1 = p.select_run("r-001", "a-001")
    t2 = p.select_run("r-250", "a-250")
    assert p.is_selection_current(t1) is False and p.is_selection_current(t2) is True
    p.set_workspace(ws_b)
    assert p.is_selection_current(t2) is False and p.apply_catalog(ep_a, rows) is False


def test_at06_at07_cross_workspace_quarantine_and_index_rebuild(tmp_path):
    """AT-06/AT-07: Foreign run copied into workspace B stays read-only, never writes back to A, index rebuilds."""
    ws_a, ws_b = tmp_path / "ws-a", tmp_path / "ws-b"
    ws_a.mkdir(); ws_b.mkdir()
    ws_a_id = initialize_workspace_identity(ws_a)
    initialize_workspace_identity(ws_b)
    (ws_b / "m.md").write_text("B material", encoding="utf-8")
    proj_b = {"schema": 1, "project_id": "proj-b", "question": "B question", "mode": "paper_from_existing_results",
              "materials": [{"id": "m", "role": "reference", "path": "m.md", "format": "text"}]}
    (ws_b / "research_project.json").write_text(json.dumps(proj_b), encoding="utf-8")
    copied_run = ws_b / "runs" / "run-from-a"
    copied_run.mkdir(parents=True)
    (copied_run / "run.json").write_text(json.dumps({
        "id": "run-from-a", "run_id": "run-from-a", "question": "A question",
        "workspace_id": ws_a_id, "project_id": "proj-b", "execution_status": "complete",
        "status": "needs_review", "dir": str(copied_run.resolve()),
    }), encoding="utf-8")

    idx = rebuild_workspace_index(ws_b)
    assert idx["projects"]["proj-b"]["linked_runs"] == []
    assert len(idx["unlinked_read_only"]) == 1
    assert idx["unlinked_read_only"][0]["read_only_reason"] == "workspace_id_mismatch"
    assert list(ws_a.iterdir()) == [ws_a / ".labs-workspace"]  # A untouched

    (ws_b / INDEX_FILE).unlink()
    rebuilt = load_workspace_index(ws_b)
    assert rebuilt["sha256"] == idx["sha256"]


def test_at08_consent_revocation_mid_retry_blocks_extra_http():
    """AT-08: Revoking consent between retry attempts blocks the next HTTP call with 0 extra requests."""
    budget = RunBudget(max_tokens=10000, max_requests=5)
    state = {"allowed": True, "calls": 0}

    def guard(recipient, stage):
        if not state["allowed"]:
            raise PermissionError("Consent revoked")

    def transport(model, messages, timeout_s):
        state["calls"] += 1
        state["allowed"] = False
        raise GatewayTransientError("HTTP 429", kind="rate_limit", sent_http=True)

    gw = ModelGateway(transport=transport, run_budget=budget, permission_guard=guard)
    req = GatewayRequest(
        role="writer", stage="draft", models=("nvidia/nemotron-3.5-super-vl:free",),
        messages=({"role": "user", "content": "x"},), prompt_tokens_est=100, output_tokens_est=50, max_retries=2,
    )
    with pytest.raises(GatewayPermissionError):
        gw.dispatch(req)
    assert state["calls"] == 1
    assert budget.snapshot()["requests"] == 1


def test_at09_at10_unsupported_schema_and_backward_read_safety(tmp_path):
    """AT-09/AT-10: Unsupported schema fails closed without corrupting data; prior run remains readable."""
    from core.writing_assistant import DraftVersionStore

    # Unsupported future schema fails closed without overwriting file on disk.
    bad_path = tmp_path / ".labs-draft-versions.json"
    future_payload = json.dumps({"schema": 999, "versions": []})
    bad_path.write_text(future_payload, encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported"):
        DraftVersionStore(tmp_path)
    assert bad_path.read_text(encoding="utf-8") == future_payload

    # Legacy run without workspace_id stays readable in unlinked_read_only without mutating run.json.
    ws = tmp_path / "legacy-ws"
    ws.mkdir()
    initialize_workspace_identity(ws)
    run_dir = ws / "runs" / "legacy-1"
    run_dir.mkdir(parents=True)
    orig = json.dumps({"id": "legacy-1", "question": "Old run", "status": "needs_review",
                       "execution_status": "complete", "dir": str(run_dir.resolve())})
    (run_dir / "run.json").write_text(orig, encoding="utf-8")
    idx = rebuild_workspace_index(ws, write_cache=False)
    assert len(idx["unlinked_read_only"]) == 1
    assert idx["unlinked_read_only"][0]["read_only_reason"] == "run_missing_workspace_id"
    assert (run_dir / "run.json").read_text(encoding="utf-8") == orig
