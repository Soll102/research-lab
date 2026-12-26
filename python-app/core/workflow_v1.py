"""Release v1.0 13-step research workflow domain model and state machine.

Pure domain module: no PySide6, no HTTP clients, no benchmark imports.
Uses Pydantic v2 for strict schema validation and deterministic SHA-256 hashing
so Gate #1 (S07) and Gate #2 (S12) approvals bind to exact upstream content.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class WorkflowPhase(str, Enum):
    DISCOVERY = "discovery"
    DESIGN = "design"
    EXECUTION = "execution"
    PUBLICATION = "publication"


class StepId(str, Enum):
    S01_IDEA = "S01_IDEA"
    S02_NOVELTY_FEASIBILITY = "S02_NOVELTY_FEASIBILITY"
    S03_LITERATURE = "S03_LITERATURE"
    S04_RESEARCH_GAP = "S04_RESEARCH_GAP"
    S05_HYPOTHESIS_METHOD = "S05_HYPOTHESIS_METHOD"
    S06_EXPERIMENT_DESIGN = "S06_EXPERIMENT_DESIGN"
    S07_USER_APPROVAL = "S07_USER_APPROVAL"
    S08_EXECUTION = "S08_EXECUTION"
    S09_STATISTICS = "S09_STATISTICS"
    S10_REPORT_WRITING = "S10_REPORT_WRITING"
    S11_REVIEW_REVISION = "S11_REVIEW_REVISION"
    S12_FINAL_APPROVAL = "S12_FINAL_APPROVAL"
    S13_EXPORT = "S13_EXPORT"


STEP_ORDER: tuple[StepId, ...] = tuple(StepId)
STEP_INDEX: dict[StepId, int] = {step: idx for idx, step in enumerate(STEP_ORDER)}
GATE_STEPS: frozenset[StepId] = frozenset({StepId.S07_USER_APPROVAL, StepId.S12_FINAL_APPROVAL})
PLAN_STEPS: tuple[StepId, ...] = STEP_ORDER[:6]
MANUSCRIPT_STEPS: tuple[StepId, ...] = (StepId.S10_REPORT_WRITING, StepId.S11_REVIEW_REVISION)


class StepMeta(BaseModel):
    model_config = ConfigDict(frozen=True)

    step_id: StepId
    number: int
    phase: WorkflowPhase
    title_vi: str
    title_en: str
    is_gate: bool = False


STEP_METADATA: dict[StepId, StepMeta] = {
    StepId.S01_IDEA: StepMeta(
        step_id=StepId.S01_IDEA, number=1, phase=WorkflowPhase.DISCOVERY,
        title_vi="Ý tưởng nghiên cứu", title_en="Research Idea",
    ),
    StepId.S02_NOVELTY_FEASIBILITY: StepMeta(
        step_id=StepId.S02_NOVELTY_FEASIBILITY, number=2, phase=WorkflowPhase.DISCOVERY,
        title_vi="Đánh giá tính mới và khả thi", title_en="Novelty & Feasibility",
    ),
    StepId.S03_LITERATURE: StepMeta(
        step_id=StepId.S03_LITERATURE, number=3, phase=WorkflowPhase.DISCOVERY,
        title_vi="Tìm kiếm và sàng lọc tài liệu", title_en="Literature Search & Screening",
    ),
    StepId.S04_RESEARCH_GAP: StepMeta(
        step_id=StepId.S04_RESEARCH_GAP, number=4, phase=WorkflowPhase.DISCOVERY,
        title_vi="Xác định khoảng trống nghiên cứu", title_en="Research Gap Identification",
    ),
    StepId.S05_HYPOTHESIS_METHOD: StepMeta(
        step_id=StepId.S05_HYPOTHESIS_METHOD, number=5, phase=WorkflowPhase.DESIGN,
        title_vi="Xây dựng giả thuyết và phương pháp", title_en="Hypothesis & Methodology",
    ),
    StepId.S06_EXPERIMENT_DESIGN: StepMeta(
        step_id=StepId.S06_EXPERIMENT_DESIGN, number=6, phase=WorkflowPhase.DESIGN,
        title_vi="Thiết kế thử nghiệm", title_en="Experiment Design",
    ),
    StepId.S07_USER_APPROVAL: StepMeta(
        step_id=StepId.S07_USER_APPROVAL, number=7, phase=WorkflowPhase.DESIGN,
        title_vi="Người dùng phê duyệt", title_en="User Plan Approval (Gate #1)", is_gate=True,
    ),
    StepId.S08_EXECUTION: StepMeta(
        step_id=StepId.S08_EXECUTION, number=8, phase=WorkflowPhase.EXECUTION,
        title_vi="Thực hiện và thu thập kết quả", title_en="Execution & Result Collection",
    ),
    StepId.S09_STATISTICS: StepMeta(
        step_id=StepId.S09_STATISTICS, number=9, phase=WorkflowPhase.EXECUTION,
        title_vi="Phân tích thống kê", title_en="Statistical Analysis",
    ),
    StepId.S10_REPORT_WRITING: StepMeta(
        step_id=StepId.S10_REPORT_WRITING, number=10, phase=WorkflowPhase.PUBLICATION,
        title_vi="Viết báo cáo hoàn chỉnh", title_en="Full Report Writing",
    ),
    StepId.S11_REVIEW_REVISION: StepMeta(
        step_id=StepId.S11_REVIEW_REVISION, number=11, phase=WorkflowPhase.PUBLICATION,
        title_vi="Phản biện và chỉnh sửa", title_en="Peer Review & Revision",
    ),
    StepId.S12_FINAL_APPROVAL: StepMeta(
        step_id=StepId.S12_FINAL_APPROVAL, number=12, phase=WorkflowPhase.PUBLICATION,
        title_vi="Người dùng duyệt bản cuối", title_en="Final Sign-off (Gate #2)", is_gate=True,
    ),
    StepId.S13_EXPORT: StepMeta(
        step_id=StepId.S13_EXPORT, number=13, phase=WorkflowPhase.PUBLICATION,
        title_vi="Xuất báo cáo", title_en="Export Report",
    ),
}


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    APPROVED = "approved"
    REJECTED = "rejected"
    STALE = "stale"
    FAILED = "failed"


class BudgetSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed_http_attempts: int = Field(default=0, ge=0)
    reserved_requests: int = Field(default=0, ge=0)
    reserved_tokens: int = Field(default=0, ge=0)
    actual_tokens: int | None = Field(default=None, ge=0)
    max_requests: int = Field(default=40, ge=1)
    max_tokens: int = Field(default=500_000, ge=1_000)
    usage_complete: bool = True


class ApprovalReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_step: StepId
    decision: Literal["approved", "rejected"]
    target_sha256: str = Field(min_length=64, max_length=64)
    decided_at: str
    reviewer_note: str = ""
    scope_summary: str = ""


class StepRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: StepId
    status: StepStatus = StepStatus.PENDING
    attempt: int = Field(default=0, ge=0)
    artifact_path: str = ""
    content_sha256: str = ""
    summary: str = ""
    error_message: str = ""
    started_at: str = ""
    finished_at: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class WorkflowTransitionError(ValueError):
    """Raised when a workflow transition violates step order, gates, or bounds."""


class WorkflowState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    run_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    project_id: str = ""
    title: str = Field(min_length=1)
    created_at: str
    updated_at: str
    current_step: StepId = StepId.S01_IDEA
    revision_round: int = Field(default=0, ge=0)
    max_revision_rounds: int = Field(default=2, ge=1, le=10)
    budget: BudgetSnapshot = Field(default_factory=BudgetSnapshot)
    steps: dict[StepId, StepRecord] = Field(default_factory=dict)
    approvals: dict[StepId, ApprovalReceipt] = Field(default_factory=dict)

    def is_finished(self) -> bool:
        return self.steps[StepId.S13_EXPORT].status == StepStatus.COMPLETED


def new_workflow(
    *,
    run_id: str,
    workspace_id: str,
    title: str,
    project_id: str = "",
    max_requests: int = 40,
    max_tokens: int = 500_000,
    max_revision_rounds: int = 2,
) -> WorkflowState:
    now = _utc_now()
    steps = {step: StepRecord(step_id=step) for step in STEP_ORDER}
    return WorkflowState(
        run_id=run_id,
        workspace_id=workspace_id,
        project_id=project_id,
        title=title.strip() or "Untitled Research",
        created_at=now,
        updated_at=now,
        current_step=StepId.S01_IDEA,
        max_revision_rounds=max_revision_rounds,
        budget=BudgetSnapshot(max_requests=max_requests, max_tokens=max_tokens),
        steps=steps,
        approvals={},
    )


def compute_plan_hash(state: WorkflowState) -> str:
    """Deterministic digest of Steps 01–06 bound by Gate #1 (S07)."""
    bundle = [
        {
            "step": step.value,
            "content_sha256": state.steps[step].content_sha256,
            "artifact_path": state.steps[step].artifact_path,
        }
        for step in PLAN_STEPS
    ]
    return _canonical_sha256(bundle)


def compute_manuscript_hash(state: WorkflowState) -> str:
    """Deterministic digest of Steps 10–11 bound by Gate #2 (S12)."""
    bundle = {
        "revision_round": state.revision_round,
        "steps": [
            {
                "step": step.value,
                "content_sha256": state.steps[step].content_sha256,
                "artifact_path": state.steps[step].artifact_path,
            }
            for step in MANUSCRIPT_STEPS
        ],
    }
    return _canonical_sha256(bundle)


def _gate_target_hash(state: WorkflowState, gate_step: StepId) -> str:
    if gate_step == StepId.S07_USER_APPROVAL:
        return compute_plan_hash(state)
    if gate_step == StepId.S12_FINAL_APPROVAL:
        return compute_manuscript_hash(state)
    raise WorkflowTransitionError(f"{gate_step.value} is not a human approval gate.")


def _step_satisfied(record: StepRecord) -> bool:
    if record.step_id in GATE_STEPS:
        return record.status == StepStatus.APPROVED
    return record.status == StepStatus.COMPLETED


def _record_digest(record: StepRecord) -> str:
    return _canonical_sha256({"payload": record.payload, "artifact_path": record.artifact_path,
                              "summary": record.summary})


def can_enter_step(state: WorkflowState, step_id: StepId) -> tuple[bool, str]:
    """Return (allowed, reason) enforcing linear prerequisites and gate hashes."""
    idx = STEP_INDEX[step_id]
    for prev in STEP_ORDER[:idx]:
        prev_rec = state.steps[prev]
        if prev_rec.step_id != prev or not _step_satisfied(prev_rec):
            return False, f"Upstream step {prev.value} is {prev_rec.status.value}."
        if prev not in GATE_STEPS and prev_rec.content_sha256 != _record_digest(prev_rec):
            return False, f"Upstream step {prev.value} has changed. Review it again."
        if prev == StepId.S01_IDEA and prev_rec.payload.get("title", state.title) != state.title:
            return False, "Study title changed. Save the idea again."

    if idx > STEP_INDEX[StepId.S07_USER_APPROVAL]:
        receipt = state.approvals.get(StepId.S07_USER_APPROVAL)
        if receipt is None or receipt.gate_step != StepId.S07_USER_APPROVAL or receipt.decision != "approved":
            return False, "Gate #1 (S07_USER_APPROVAL) has not been approved."
        if receipt.target_sha256 != compute_plan_hash(state):
            return False, "Gate #1 approval is stale: plan hash changed since approval."

    if idx > STEP_INDEX[StepId.S12_FINAL_APPROVAL]:
        receipt = state.approvals.get(StepId.S12_FINAL_APPROVAL)
        if receipt is None or receipt.gate_step != StepId.S12_FINAL_APPROVAL or receipt.decision != "approved":
            return False, "Gate #2 (S12_FINAL_APPROVAL) has not been approved."
        if receipt.target_sha256 != compute_manuscript_hash(state):
            return False, "Gate #2 approval is stale: manuscript hash changed since approval."

    return True, ""


def _clone(state: WorkflowState) -> WorkflowState:
    return state.model_copy(deep=True)


def _mark_downstream_stale(state: WorkflowState, after_step: StepId) -> None:
    idx = STEP_INDEX[after_step]
    if idx < STEP_INDEX[StepId.S11_REVIEW_REVISION]:
        state.revision_round = 0
    for downstream in STEP_ORDER[idx + 1:]:
        rec = state.steps[downstream]
        if rec.status != StepStatus.PENDING:
            rec.status = StepStatus.STALE
        if downstream in state.approvals:
            del state.approvals[downstream]


def start_step(state: WorkflowState, step_id: StepId) -> WorkflowState:
    if step_id in GATE_STEPS:
        raise WorkflowTransitionError(f"Use decide_gate() for human gate {step_id.value}.")
    allowed, reason = can_enter_step(state, step_id)
    if not allowed:
        raise WorkflowTransitionError(f"Cannot start {step_id.value}: {reason}")
    nxt = _clone(state)
    now = _utc_now()
    rec = nxt.steps[step_id]
    rec.status = StepStatus.RUNNING
    rec.attempt += 1
    rec.started_at = now
    rec.error_message = ""
    nxt.current_step = step_id
    nxt.updated_at = now
    return nxt


def complete_step(
    state: WorkflowState,
    step_id: StepId,
    *,
    payload: dict[str, Any] | None = None,
    artifact_path: str = "",
    summary: str = "",
) -> WorkflowState:
    if step_id in GATE_STEPS:
        raise WorkflowTransitionError(f"Use decide_gate() for human gate {step_id.value}.")
    allowed, reason = can_enter_step(state, step_id)
    if not allowed:
        raise WorkflowTransitionError(f"Cannot complete {step_id.value}: {reason}")

    nxt = _clone(state)
    now = _utc_now()
    data = dict(payload or {})
    rec = nxt.steps[step_id]
    rec.status = StepStatus.COMPLETED
    rec.payload = data
    rec.artifact_path = artifact_path
    rec.summary = summary
    new_hash = _record_digest(rec)
    changed_existing = bool(rec.content_sha256) and rec.content_sha256 != new_hash
    rec.content_sha256 = new_hash
    rec.error_message = ""
    if not rec.started_at:
        rec.started_at = now
    rec.finished_at = now

    if changed_existing:
        _mark_downstream_stale(nxt, step_id)

    idx = STEP_INDEX[step_id]
    if idx + 1 < len(STEP_ORDER):
        next_step = STEP_ORDER[idx + 1]
        nxt.current_step = next_step
        if next_step in GATE_STEPS:
            nxt.steps[next_step].status = StepStatus.WAITING_APPROVAL
    else:
        nxt.current_step = step_id

    nxt.updated_at = now
    return nxt


def fail_step(state: WorkflowState, step_id: StepId, error_message: str) -> WorkflowState:
    if step_id in GATE_STEPS:
        raise WorkflowTransitionError(f"Human gate {step_id.value} cannot fail; reject it instead.")
    nxt = _clone(state)
    now = _utc_now()
    rec = nxt.steps[step_id]
    rec.status = StepStatus.FAILED
    rec.error_message = error_message.strip() or "Unknown error"
    rec.finished_at = now
    nxt.current_step = step_id
    nxt.updated_at = now
    return nxt


def decide_gate(
    state: WorkflowState,
    gate_step: StepId,
    *,
    approved: bool,
    note: str = "",
    scope_summary: str = "",
) -> WorkflowState:
    if gate_step not in GATE_STEPS:
        raise WorkflowTransitionError(f"{gate_step.value} is not a human approval gate.")
    if state.current_step != gate_step or state.steps[gate_step].status != StepStatus.WAITING_APPROVAL:
        raise WorkflowTransitionError("This gate is not awaiting approval.")
    allowed, reason = can_enter_step(state, gate_step)
    if not allowed:
        raise WorkflowTransitionError(f"Cannot decide {gate_step.value}: {reason}")

    nxt = _clone(state)
    now = _utc_now()
    digest = _gate_target_hash(nxt, gate_step)
    decision: Literal["approved", "rejected"] = "approved" if approved else "rejected"
    nxt.approvals[gate_step] = ApprovalReceipt(
        gate_step=gate_step,
        decision=decision,
        target_sha256=digest,
        decided_at=now,
        reviewer_note=note.strip(),
        scope_summary=scope_summary.strip(),
    )

    rec = nxt.steps[gate_step]
    rec.status = StepStatus.APPROVED if approved else StepStatus.REJECTED
    rec.content_sha256 = digest
    rec.summary = note.strip() or decision
    rec.finished_at = now

    if approved:
        idx = STEP_INDEX[gate_step]
        if idx + 1 < len(STEP_ORDER):
            nxt.current_step = STEP_ORDER[idx + 1]
    else:
        target = StepId.S05_HYPOTHESIS_METHOD if gate_step == StepId.S07_USER_APPROVAL else StepId.S11_REVIEW_REVISION
        if target == StepId.S11_REVIEW_REVISION and state.revision_round >= state.max_revision_rounds:
            raise WorkflowTransitionError("Revision limit reached. Edit the plan to start a new draft.")
        _mark_downstream_stale(nxt, gate_step)
        nxt.steps[target].status = StepStatus.STALE
        if target == StepId.S05_HYPOTHESIS_METHOD:
            nxt.steps[StepId.S06_EXPERIMENT_DESIGN].status = StepStatus.STALE
        nxt.current_step = target

    nxt.updated_at = now
    return nxt


def request_revision_round(state: WorkflowState, *, note: str = "") -> WorkflowState:
    """Start a bounded review/revision iteration at S11_REVIEW_REVISION."""
    if state.revision_round >= state.max_revision_rounds:
        raise WorkflowTransitionError(
            f"Revision limit reached ({state.revision_round}/{state.max_revision_rounds})."
        )
    allowed, reason = can_enter_step(state, StepId.S11_REVIEW_REVISION)
    if not allowed:
        raise WorkflowTransitionError(f"Cannot request revision: {reason}")

    nxt = _clone(state)
    now = _utc_now()
    nxt.revision_round += 1
    rec = nxt.steps[StepId.S11_REVIEW_REVISION]
    rec.status = StepStatus.PENDING
    rec.summary = note.strip()
    _mark_downstream_stale(nxt, StepId.S11_REVIEW_REVISION)
    nxt.current_step = StepId.S11_REVIEW_REVISION
    nxt.updated_at = now
    return nxt


def invalidate_on_edit(state: WorkflowState, edited_step: StepId) -> WorkflowState:
    """Mark all downstream steps stale and drop downstream approvals after editing a step."""
    nxt = _clone(state)
    _mark_downstream_stale(nxt, edited_step)
    nxt.current_step = edited_step
    nxt.updated_at = _utc_now()
    return nxt


def next_actionable_step(state: WorkflowState) -> StepId | None:
    """Return the earliest step that still needs execution or human approval."""
    for step in STEP_ORDER:
        if not _step_satisfied(state.steps[step]):
            return step
    return None
