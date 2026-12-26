"""Compact PySide6 13-step Research Lab v1.0 workflow panel.

Provides a lightweight, self-contained studio view:
- Left rail: 13-step stepper grouped across 4 phases with live status badges + budget HUD.
- Right workspace: Idea input (S01), Gate #1 & Gate #2 explicit approval controls (S07/S12),
  CSV result import (S08), SciPy statistics preview (S09), manuscript preview (S10-S11),
  and export summary (S13).
- Non-blocking background execution via QThread with Stop/Cancel and SQLite persistence.
"""
from __future__ import annotations

import json
from pathlib import Path
import threading
import uuid

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .llm_router import LLMRouter, RouterConfig
from .workflow_engine import ResearchFlowEngine
from .workflow_store import WorkflowStore
from .workflow_v1 import (
    GATE_STEPS,
    STEP_METADATA,
    STEP_ORDER,
    StepId,
    StepStatus,
    WorkflowState,
    new_workflow,
)

_STATUS_BADGE: dict[StepStatus, str] = {
    StepStatus.PENDING: "○",
    StepStatus.RUNNING: "◉",
    StepStatus.WAITING_APPROVAL: "⏸",
    StepStatus.COMPLETED: "✓",
    StepStatus.APPROVED: "✔",
    StepStatus.REJECTED: "✕",
    StepStatus.STALE: "↻",
    StepStatus.FAILED: "!",
}


class _WorkflowWorker(QThread):
    progress = Signal(str, str)
    finished_state = Signal(object)
    failed = Signal(str)

    def __init__(self, engine: ResearchFlowEngine, state: WorkflowState, parent=None) -> None:
        super().__init__(parent)
        self._engine = engine
        self._state = state

    def run(self) -> None:
        try:
            updated = self._engine.run_until_pause(self._state)
            self.finished_state.emit(updated)
        except Exception as exc:
            self.failed.emit(str(exc))


class WorkflowV1Widget(QWidget):
    """Lightweight 13-step research workflow UI backed by SQLite WAL + ResearchFlowEngine."""

    stateChanged = Signal(object)

    def __init__(
        self,
        *,
        store: WorkflowStore,
        run_root: Path,
        router_config: RouterConfig | None = None,
        transport=None,
        search_fn=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._run_root = Path(run_root)
        self._router_config = router_config or RouterConfig()
        self._transport = transport
        self._search_fn = search_fn
        self._stop_event = threading.Event()
        self._worker: _WorkflowWorker | None = None
        self._state: WorkflowState = new_workflow(
            run_id=f"wf-{uuid.uuid4().hex[:8]}",
            workspace_id="default",
            title="New Research Study",
        )
        self._build_ui()
        self._refresh_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # Top toolbar
        top = QHBoxLayout()
        self._title_edit = QLineEdit(self._state.title)
        self._title_edit.setPlaceholderText("Research title...")
        self._run_btn = QPushButton("Run / Continue")
        self._run_btn.setObjectName("primary")
        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setEnabled(False)
        self._budget_lbl = QLabel("Requests: 0/40 · Tokens: —")
        top.addWidget(QLabel("Study:"))
        top.addWidget(self._title_edit, 1)
        top.addWidget(self._budget_lbl)
        top.addWidget(self._run_btn)
        top.addWidget(self._stop_btn)
        root.addLayout(top)

        splitter = QSplitter(Qt.Horizontal)

        # Left 13-step rail
        self._step_list = QListWidget()
        self._step_list.setMinimumWidth(260)
        for step_id in STEP_ORDER:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, step_id.value)
            self._step_list.addItem(item)
        splitter.addWidget(self._step_list)

        # Right detail pane
        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(8, 0, 0, 0)
        rlay.setSpacing(8)

        self._step_header = QLabel("")
        self._step_header.setObjectName("deskHeading")
        rlay.addWidget(self._step_header)

        # Idea box (shown at S01)
        self._idea_frame = QFrame()
        ilay = QVBoxLayout(self._idea_frame)
        ilay.setContentsMargins(0, 0, 0, 0)
        self._idea_edit = QPlainTextEdit()
        self._idea_edit.setPlaceholderText("Describe your research idea, domain, and constraints...")
        self._idea_edit.setMaximumHeight(120)
        self._save_idea_btn = QPushButton("Save Idea (Step 01)")
        ilay.addWidget(self._idea_edit)
        ilay.addWidget(self._save_idea_btn)
        rlay.addWidget(self._idea_frame)

        # CSV import box (shown at S08)
        self._csv_frame = QFrame()
        clay = QHBoxLayout(self._csv_frame)
        clay.setContentsMargins(0, 0, 0, 0)
        self._metric_edit = QLineEdit()
        self._metric_edit.setPlaceholderText("Metric column (e.g. accuracy)")
        self._group_edit = QLineEdit()
        self._group_edit.setPlaceholderText("Group column (e.g. method)")
        self._import_csv_btn = QPushButton("Import CSV Results (Step 08)")
        clay.addWidget(self._metric_edit)
        clay.addWidget(self._group_edit)
        clay.addWidget(self._import_csv_btn)
        rlay.addWidget(self._csv_frame)

        # Gate approval bar (shown at S07 / S12)
        self._gate_frame = QFrame()
        glay = QHBoxLayout(self._gate_frame)
        glay.setContentsMargins(0, 0, 0, 0)
        self._gate_note = QLineEdit()
        self._gate_note.setPlaceholderText("Approval or revision note...")
        self._approve_btn = QPushButton("Approve Gate")
        self._approve_btn.setObjectName("primary")
        self._reject_btn = QPushButton("Reject / Revise")
        glay.addWidget(self._gate_note, 1)
        glay.addWidget(self._approve_btn)
        glay.addWidget(self._reject_btn)
        rlay.addWidget(self._gate_frame)

        # Step output viewer
        self._output_view = QPlainTextEdit()
        self._output_view.setReadOnly(True)
        rlay.addWidget(self._output_view, 1)

        self._status_lbl = QLabel("Ready.")
        rlay.addWidget(self._status_lbl)

        splitter.addWidget(right)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        # Signals
        self._step_list.currentRowChanged.connect(self._on_step_selected)
        self._save_idea_btn.clicked.connect(self._on_save_idea)
        self._import_csv_btn.clicked.connect(self._on_import_csv)
        self._approve_btn.clicked.connect(lambda: self._on_decide_gate(True))
        self._reject_btn.clicked.connect(lambda: self._on_decide_gate(False))
        self._run_btn.clicked.connect(self._on_run)
        self._stop_btn.clicked.connect(self._on_stop)

    def load_state(self, state: WorkflowState) -> None:
        self._state = state
        self._title_edit.setText(state.title)
        self._refresh_ui()

    def state(self) -> WorkflowState:
        return self._state

    def _build_engine(self) -> ResearchFlowEngine:
        router = LLMRouter(
            self._router_config,
            budget=self._state.budget,
            transport=self._transport,
            should_stop=self._stop_event.is_set,
        )
        return ResearchFlowEngine(
            router=router,
            store=self._store,
            run_dir=self._run_root / self._state.run_id,
            search_fn=self._search_fn,
        )

    def _selected_step(self) -> StepId:
        row = self._step_list.currentRow()
        if 0 <= row < len(STEP_ORDER):
            return STEP_ORDER[row]
        return self._state.current_step

    def _refresh_ui(self) -> None:
        b = self._state.budget
        tok = str(b.actual_tokens) if b.actual_tokens is not None else "—"
        self._budget_lbl.setText(f"Requests: {b.confirmed_http_attempts}/{b.max_requests} · Tokens: {tok}")

        for idx, step_id in enumerate(STEP_ORDER):
            meta = STEP_METADATA[step_id]
            rec = self._state.steps[step_id]
            badge = _STATUS_BADGE.get(rec.status, "○")
            gate_tag = " [GATE]" if meta.is_gate else ""
            self._step_list.item(idx).setText(f"{badge} {meta.number:02d}. {meta.title_vi}{gate_tag}")

        target_row = STEP_ORDER.index(self._state.current_step)
        if self._step_list.currentRow() < 0:
            self._step_list.setCurrentRow(target_row)
        self._render_step(self._selected_step())

    def _on_step_selected(self, _row: int) -> None:
        self._render_step(self._selected_step())

    def _render_step(self, step_id: StepId) -> None:
        meta = STEP_METADATA[step_id]
        rec = self._state.steps[step_id]
        self._step_header.setText(f"{meta.number:02d}. {meta.title_vi} ({rec.status.value})")
        self._idea_frame.setVisible(step_id == StepId.S01_IDEA)
        self._csv_frame.setVisible(step_id == StepId.S08_EXECUTION)
        self._gate_frame.setVisible(step_id in GATE_STEPS and rec.status == StepStatus.WAITING_APPROVAL)

        if step_id == StepId.S01_IDEA and rec.payload.get("idea") and not self._idea_edit.toPlainText().strip():
            self._idea_edit.setPlainText(str(rec.payload["idea"]))

        if step_id == StepId.S09_STATISTICS and rec.payload.get("tables_markdown"):
            self._output_view.setPlainText(str(rec.payload["tables_markdown"]))
        elif step_id in (StepId.S10_REPORT_WRITING, StepId.S11_REVIEW_REVISION) and rec.payload.get("markdown"):
            self._output_view.setPlainText(str(rec.payload["markdown"]))
        elif rec.payload:
            self._output_view.setPlainText(json.dumps(rec.payload, indent=2, ensure_ascii=False))
        elif rec.error_message:
            self._output_view.setPlainText(f"Error: {rec.error_message}")
        else:
            self._output_view.setPlainText(rec.summary or "Not started yet.")

    def _on_save_idea(self) -> None:
        text = self._idea_edit.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, "Idea required", "Enter a research idea first.")
            return
        self._state.title = self._title_edit.text().strip() or self._state.title
        engine = self._build_engine()
        self._state = engine.submit_idea(self._state, idea_text=text)
        self._status_lbl.setText("Step 01 saved. Ready to run Steps 02–06.")
        self._refresh_ui()
        self.stateChanged.emit(self._state)

    def _on_import_csv(self) -> None:
        metric_col = self._metric_edit.text().strip()
        if not metric_col:
            QMessageBox.warning(self, "Metric required", "Specify the metric column name first.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Select CSV Results", str(self._run_root), "CSV Files (*.csv)")
        if not path:
            return
        engine = self._build_engine()
        self._state = engine.submit_results(
            self._state,
            csv_path=path,
            metric_col=metric_col,
            group_col=self._group_edit.text().strip(),
        )
        self._status_lbl.setText("Step 08 results imported. Ready for Step 09 statistical analysis.")
        self._refresh_ui()
        self.stateChanged.emit(self._state)

    def _on_decide_gate(self, approved: bool) -> None:
        step = self._selected_step()
        if step not in GATE_STEPS:
            return
        engine = self._build_engine()
        try:
            self._state = engine.approve_gate(self._state, step, approved=approved, note=self._gate_note.text())
        except Exception as exc:
            QMessageBox.warning(self, "Gate error", str(exc))
            return
        self._gate_note.clear()
        self._status_lbl.setText(f"{step.value}: {'approved' if approved else 'rejected'}.")
        self._refresh_ui()
        self.stateChanged.emit(self._state)

    def _on_run(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._stop_event.clear()
        self._run_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._status_lbl.setText("Running workflow...")
        engine = self._build_engine()
        self._worker = _WorkflowWorker(engine, self._state, self)
        self._worker.finished_state.connect(self._on_worker_done)
        self._worker.failed.connect(self._on_worker_failed)
        self._worker.start()

    def _on_stop(self) -> None:
        self._stop_event.set()
        self._status_lbl.setText("Stopping after current request...")

    def _on_worker_done(self, state: WorkflowState) -> None:
        self._state = state
        self._run_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._status_lbl.setText(f"Paused/Completed at {state.current_step.value}.")
        self._refresh_ui()
        self.stateChanged.emit(self._state)

    def _on_worker_failed(self, message: str) -> None:
        self._run_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._status_lbl.setText(f"Stopped with error: {message}")
        self._refresh_ui()
