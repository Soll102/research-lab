"""Phase 0 tests for the Release v1.0 13-step workflow state machine and SQLite WAL store."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.workflow_store import WorkflowStore
from core.workflow_v1 import (
    STEP_METADATA,
    STEP_ORDER,
    StepId,
    StepStatus,
    WorkflowTransitionError,
    can_enter_step,
    complete_step,
    compute_manuscript_hash,
    compute_plan_hash,
    decide_gate,
    fail_step,
    invalidate_on_edit,
    new_workflow,
    next_actionable_step,
    request_revision_round,
    start_step,
)


def _complete_steps(state, steps, *, prefix="ok"):
    for step in steps:
        state = start_step(state, step)
        state = complete_step(
            state,
            step,
            payload={"step": step.value, "tag": prefix},
            artifact_path=f"artifacts/{step.value.lower()}.json",
            summary=f"Completed {step.value}",
        )
    return state


def test_full_13_step_happy_path_and_gate_bindings():
    assert len(STEP_ORDER) == 13
    assert set(STEP_METADATA.keys()) == set(STEP_ORDER)

    state = new_workflow(run_id="run-001", workspace_id="ws-alpha", title="Sparse Attention Study")
    assert next_actionable_step(state) == StepId.S01_IDEA

    state = _complete_steps(state, STEP_ORDER[:6])
    assert state.current_step == StepId.S07_USER_APPROVAL
    assert state.steps[StepId.S07_USER_APPROVAL].status == StepStatus.WAITING_APPROVAL

    allowed, reason = can_enter_step(state, StepId.S08_EXECUTION)
    assert not allowed
    assert "S07_USER_APPROVAL" in reason

    plan_hash = compute_plan_hash(state)
    state = decide_gate(
        state,
        StepId.S07_USER_APPROVAL,
        approved=True,
        note="Plan and budget verified",
        scope_summary="Local sandbox + 10 locked papers",
    )
    assert state.steps[StepId.S07_USER_APPROVAL].status == StepStatus.APPROVED
    assert state.approvals[StepId.S07_USER_APPROVAL].target_sha256 == plan_hash
    assert state.current_step == StepId.S08_EXECUTION

    state = _complete_steps(
        state,
        (
            StepId.S08_EXECUTION,
            StepId.S09_STATISTICS,
            StepId.S10_REPORT_WRITING,
            StepId.S11_REVIEW_REVISION,
        ),
    )
    assert state.current_step == StepId.S12_FINAL_APPROVAL
    assert state.steps[StepId.S12_FINAL_APPROVAL].status == StepStatus.WAITING_APPROVAL

    with pytest.raises(WorkflowTransitionError):
        start_step(state, StepId.S13_EXPORT)

    manuscript_hash = compute_manuscript_hash(state)
    state = decide_gate(state, StepId.S12_FINAL_APPROVAL, approved=True, note="Ready for export")
    assert state.approvals[StepId.S12_FINAL_APPROVAL].target_sha256 == manuscript_hash

    state = _complete_steps(state, (StepId.S13_EXPORT,))
    assert state.is_finished()
    assert next_actionable_step(state) is None


def test_gate_rejection_blocks_downstream_execution():
    state = new_workflow(run_id="run-002", workspace_id="ws-alpha", title="Rejected Plan")
    state = _complete_steps(state, STEP_ORDER[:6])
    state = decide_gate(state, StepId.S07_USER_APPROVAL, approved=False, note="Need stronger baseline")

    assert state.steps[StepId.S07_USER_APPROVAL].status == StepStatus.REJECTED
    allowed, _ = can_enter_step(state, StepId.S08_EXECUTION)
    assert not allowed
    with pytest.raises(WorkflowTransitionError):
        start_step(state, StepId.S08_EXECUTION)


def test_upstream_edit_marks_downstream_stale_and_invalidates_gate():
    state = new_workflow(run_id="run-003", workspace_id="ws-alpha", title="Edit Invalidation")
    state = _complete_steps(state, STEP_ORDER[:6])
    old_plan_hash = compute_plan_hash(state)
    state = decide_gate(state, StepId.S07_USER_APPROVAL, approved=True)
    state = _complete_steps(state, (StepId.S08_EXECUTION,))

    # Editing Step 05 with new content must invalidate Steps 06, 07, 08 and drop Gate #1 approval.
    state = complete_step(
        state,
        StepId.S05_HYPOTHESIS_METHOD,
        payload={"hypothesis": "Revised H1"},
        summary="Updated hypothesis",
    )
    assert compute_plan_hash(state) != old_plan_hash
    assert state.steps[StepId.S06_EXPERIMENT_DESIGN].status == StepStatus.STALE
    assert state.steps[StepId.S07_USER_APPROVAL].status == StepStatus.STALE
    assert state.steps[StepId.S08_EXECUTION].status == StepStatus.STALE
    assert StepId.S07_USER_APPROVAL not in state.approvals

    allowed, _ = can_enter_step(state, StepId.S08_EXECUTION)
    assert not allowed

    # Explicit invalidate_on_edit helper also marks downstream steps stale.
    state2 = invalidate_on_edit(state, StepId.S04_RESEARCH_GAP)
    assert state2.steps[StepId.S05_HYPOTHESIS_METHOD].status == StepStatus.STALE


def test_bounded_revision_rounds_and_failure_recovery():
    state = new_workflow(
        run_id="run-004",
        workspace_id="ws-alpha",
        title="Revision Limit",
        max_revision_rounds=2,
    )
    state = _complete_steps(state, STEP_ORDER[:6])
    state = decide_gate(state, StepId.S07_USER_APPROVAL, approved=True)
    state = _complete_steps(
        state,
        (StepId.S08_EXECUTION, StepId.S09_STATISTICS, StepId.S10_REPORT_WRITING),
    )

    # Simulate a transient failure at S11 then retry cleanly.
    state = start_step(state, StepId.S11_REVIEW_REVISION)
    state = fail_step(state, StepId.S11_REVIEW_REVISION, "HTTP 429 rate limit")
    assert state.steps[StepId.S11_REVIEW_REVISION].status == StepStatus.FAILED

    state = _complete_steps(state, (StepId.S11_REVIEW_REVISION,), prefix="r0")
    state = request_revision_round(state, note="Address reviewer comment #1")
    assert state.revision_round == 1
    assert state.steps[StepId.S12_FINAL_APPROVAL].status == StepStatus.STALE

    state = _complete_steps(state, (StepId.S11_REVIEW_REVISION,), prefix="r1")
    state = request_revision_round(state, note="Address reviewer comment #2")
    assert state.revision_round == 2

    with pytest.raises(WorkflowTransitionError, match="Revision limit reached"):
        request_revision_round(state, note="Exceed limit")


def test_sqlite_wal_store_resume_and_250_run_listing(tmp_path):
    db_path = tmp_path / "workflows.sqlite3"
    store = WorkflowStore(db_path)

    state = new_workflow(
        run_id="run-resume-1",
        workspace_id="ws-1",
        project_id="proj-A",
        title="Long Context Benchmark",
    )
    state = _complete_steps(state, STEP_ORDER[:6])
    store.save_state(state, event_kind="gate_waiting", event_detail="Waiting for Gate #1")

    # Simulate app restart with a brand new WorkflowStore instance.
    reopened = WorkflowStore(db_path)
    loaded = reopened.load_state("run-resume-1")
    assert loaded is not None
    assert loaded.current_step == StepId.S07_USER_APPROVAL
    assert loaded.steps[StepId.S07_USER_APPROVAL].status == StepStatus.WAITING_APPROVAL
    assert next_actionable_step(loaded) == StepId.S07_USER_APPROVAL

    events = reopened.list_events("run-resume-1")
    assert len(events) == 1
    assert events[0].event_kind == "gate_waiting"

    # Seed 250 runs and verify fast indexed listing & search.
    for i in range(1, 251):
        row_state = new_workflow(
            run_id=f"batch-{i:03d}",
            workspace_id="ws-bench",
            project_id=f"proj-{i % 5}",
            title=f"Study Topic #{i:03d}",
        )
        reopened.save_state(row_state)

    assert reopened.count_runs(workspace_id="ws-bench") == 250
    t0 = time.perf_counter()
    first_page = reopened.list_runs(workspace_id="ws-bench", limit=50, offset=0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert len(first_page) == 50
    assert elapsed_ms < 500.0

    for target in ("batch-001", "batch-101", "batch-250"):
        found = reopened.list_runs(workspace_id="ws-bench", query=target, limit=10)
        assert [r.run_id for r in found] == [target]
