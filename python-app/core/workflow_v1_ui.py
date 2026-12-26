"""Desktop workspace for the thirteen-step research workflow."""
from __future__ import annotations

import csv
from difflib import unified_diff
from html import escape
from pathlib import Path
import re
import sqlite3
import threading
import uuid
import weakref

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QThread, Signal, QSize, QSignalBlocker
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QScrollArea, QSizePolicy, QSplitter, QTextEdit, QVBoxLayout, QWidget,
)

from . import workspace
from .loading_skeleton import use_animation
from .llm_router import LLMRouter, RouterConfig, RouterError
from .ui_icons import ClearButton, icon
from .workflow_engine import ResearchFlowEngine
from .workflow_import import ImportDialog, read_table
from .workflow_runtime import DesktopTransport, limits, settings_config
from .workflow_search import LiteratureSearch
from .workflow_v1 import (
    GATE_STEPS, PLAN_STEPS, STEP_METADATA, STEP_ORDER, StepId, StepStatus, WorkflowState,
    can_enter_step, compute_manuscript_hash, compute_plan_hash, new_workflow,
)

_LABELS = (
    "Research idea", "Novelty & feasibility", "Literature search", "Research gap",
    "Hypothesis & method", "Experiment design", "Review plan", "Collect results",
    "Statistics", "Write report", "Peer review", "Final sign-off", "Export report",
)
_PHASES = ("Discovery", "Design", "Experiment", "Writing & export")
_STATUS = {
    StepStatus.PENDING: "Pending", StepStatus.RUNNING: "Running",
    StepStatus.WAITING_APPROVAL: "Awaiting review", StepStatus.COMPLETED: "Complete",
    StepStatus.APPROVED: "Approved", StepStatus.REJECTED: "Changes requested",
    StepStatus.STALE: "Needs update", StepStatus.FAILED: "Interrupted",
}


def _label(text, style="hint"):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(style)
    return label


def _button(text, action, primary=False, symbol=None):
    button = ClearButton(text)
    if symbol:
        button.setIcon(icon(symbol, "primary" if primary else "nav_ink"))
        button.setIconSize(QSize(16, 16))
    if primary:
        button.setObjectName("primary")
    button.clicked.connect(action)
    return button


def _field(key):
    return key.replace("_", " ").capitalize()


def _details(data):
    """Render untrusted fields as escaped text, never external HTML resources."""
    parts = []
    for key, value in data.items():
        if value in (None, "", [], {}) or key == "papers":
            continue
        if isinstance(value, list):
            value = "\n".join(f"•  {item}" for item in value)
        elif isinstance(value, dict):
            value = "\n".join(f"{k} — {v}" for k, v in value.items())
        parts.append(f"<p><b>{_field(key)}</b><br>{escape(str(value)).replace(chr(10), '<br>')}</p>")
    return "".join(parts)


class _LocalDocument(QTextDocument):
    def loadResource(self, kind, url):
        # Markdown from a model may contain file paths or remote image URLs.
        return None


class _WorkflowWorker(QThread):
    progress = Signal(object, str)

    def __init__(self, engine, state, parent):
        super().__init__(parent)
        self.engine = engine
        self.state = state
        self.error = ""

    def run(self):
        try:
            if self.state.current_step == StepId.S09_STATISTICS:
                self.state = self.engine.run_step(self.state, StepId.S09_STATISTICS)
            else:
                self.state = self.engine.run_until_pause(self.state)
        except Exception as exc:
            self.error = (str(exc) if isinstance(exc, RouterError)
                          else "Step interrupted. Check the inputs and connection, then retry.")
            try:
                self.state = self.engine.store.load_state(self.state.run_id) or self.state
            except (OSError, ValueError, sqlite3.Error):
                self.error = "Could not recover the last checkpoint. Reopen the study before continuing."


class _StepList(QListWidget):
    """Keep the marker attached to the selected row, including during scrolling."""

    def __init__(self):
        super().__init__()
        self.setObjectName("workflowSteps")
        self._marker = QFrame(self.viewport())
        self._marker.setObjectName("workflowMarker")
        self._marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._marker.setFixedSize(3, 16)
        self._marker.hide()
        self._slide = QPropertyAnimation(self._marker, b"pos", self)
        self._slide.setDuration(155)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self.currentRowChanged.connect(lambda _: self._align_marker(animate=True))
        self.verticalScrollBar().valueChanged.connect(lambda _: self._align_marker())

    def _align_marker(self, animate=False):
        self._slide.stop()
        rect = self.visualItemRect(self.currentItem())
        if not rect.isValid() or not rect.intersects(self.viewport().rect()):
            self._marker.hide()
            return
        target = QPoint(1, rect.y() + (rect.height() - self._marker.height()) // 2)
        if animate and self._marker.isVisible() and use_animation(self):
            self._slide.setStartValue(self._marker.pos())
            self._slide.setEndValue(target)
            self._slide.start()
        else:
            self._marker.move(target)
        self._marker.show()

    def showEvent(self, event):
        super().showEvent(event)
        self._align_marker()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._align_marker()

    def hideEvent(self, event):
        self._slide.stop()
        super().hideEvent(event)


class WorkflowV1Widget(QWidget):
    stateChanged = Signal(object)

    def __init__(self, *, store, run_root, workspace_id="default", workspace_base=None,
                 settings=None, router_config=None, transport=None, search_fn=None, parent=None):
        super().__init__(parent)
        self._store = store
        self._run_root = Path(run_root)
        self._workspace_id = workspace_id
        self._base = workspace_base
        self._router_config = router_config or RouterConfig()
        self._transport = transport
        self._search_fn = search_fn
        self._stop_event = threading.Event()
        self._worker = None
        self._closing = False
        self._drafts = {}
        self._build_ui(settings)
        rows = store.list_runs(workspace_id=workspace_id, limit=1)
        self.load_state(store.load_state(rows[0].run_id) if rows else self._blank())

    @property
    def busy(self):
        return self._worker is not None

    def _blank(self):
        requests, tokens = limits() if self._base else (self._router_config.max_requests, self._router_config.max_tokens)
        return new_workflow(run_id=f"wf-{uuid.uuid4().hex}", workspace_id=self._workspace_id,
                            title="Untitled study", max_requests=requests, max_tokens=tokens)

    def _build_ui(self, settings):
        self.setObjectName("workflow")
        self.setAttribute(Qt.WA_StyledBackground)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        root.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(_label("Workflow v1.0", "deskHeading"))
        top.addSpacing(10)
        self._study = _label("", "title")
        self._study.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top.addWidget(self._study, 1)
        self._new_btn = _button("New study", self._new, symbol="plus")
        self._open_btn = _button("Open study…", self._open, symbol="folder-open")
        self._delete_btn = _button("Delete", self._delete)
        for button in (self._new_btn, self._open_btn, self._delete_btn):
            top.addWidget(button)
        root.addLayout(top)

        split = QSplitter(Qt.Horizontal)
        split.setObjectName("workflowSplit")
        split.setChildrenCollapsible(False)
        left = QWidget()
        left.setObjectName("workflowRail")
        rail = QVBoxLayout(left)
        rail.setContentsMargins(0, 10, 10, 0)
        rail.setSpacing(10)
        self._progress = _label("", "sectionhead")
        rail.addWidget(self._progress)
        self._step_list = _StepList()
        self._step_list.setMinimumWidth(218)
        self._step_list.setAccessibleName("Research steps")
        self._step_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        for step in STEP_ORDER:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, step.value)
            self._step_list.addItem(item)
        rail.addWidget(self._step_list)
        split.addWidget(left)

        self._pane = QFrame()
        self._pane.setObjectName("workflowPane")
        pane = QVBoxLayout(self._pane)
        pane.setContentsMargins(16, 14, 16, 14)
        pane.setSpacing(8)
        self._phase = _label("", "workflowPhase")
        pane.addWidget(self._phase)
        heading = QHBoxLayout()
        self._step_header = _label("", "deskHeading")
        self._step_header.setWordWrap(True)
        heading.addWidget(self._step_header, 1)
        self._edit_btn = _button("Edit step", self._edit)
        heading.addWidget(self._edit_btn)
        pane.addLayout(heading)

        self._idea_frame = QFrame()
        form = QVBoxLayout(self._idea_frame)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        self._title_edit = QLineEdit()
        self._title_edit.setPlaceholderText("A short name for this study")
        self._title_edit.setMaxLength(150)
        self._idea_edit = QPlainTextEdit()
        self._idea_edit.setObjectName("deskEdit")
        self._idea_edit.setMinimumHeight(80)
        self._idea_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self._idea_edit.setPlaceholderText("What do you want to investigate? Describe the question, population and outcome.")
        self._domain = QLineEdit()
        self._domain.setPlaceholderText("Optional field or discipline")
        self._constraints = QLineEdit()
        self._constraints.setPlaceholderText("Optional limits on data, time or methods")
        for text, widget in (("Study title", self._title_edit), ("Research question", self._idea_edit),
                             ("Domain", self._domain), ("Constraints", self._constraints)):
            widget.setAccessibleName(text)
            form.addWidget(_label(text, "sectionhead"))
            form.addWidget(widget, 1 if widget is self._idea_edit else 0)
        self._save_idea_btn = _button("Save idea", self._on_save_idea, symbol="save")
        row = QHBoxLayout()
        row.addWidget(self._save_idea_btn)
        note = _label("Saved locally. You can review recipients before sending.")
        note.setWordWrap(True)
        row.addWidget(note, 1)
        form.addLayout(row)
        pane.addWidget(self._idea_frame, 1)

        self._view_mode = QComboBox()
        self._view_mode.setAccessibleName("Manuscript view")
        self._view_mode.currentIndexChanged.connect(self._show_manuscript)
        pane.addWidget(self._view_mode)
        self._output_view = QTextEdit()
        self._output_view.setDocument(_LocalDocument(self._output_view))
        self._output_view.setReadOnly(True)
        self._output_view.setMinimumHeight(120)
        self._output_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self._output_view.setObjectName("workflowReview")
        pane.addWidget(self._output_view, 1)
        self._csv_frame = QFrame()
        csv = QHBoxLayout(self._csv_frame)
        csv.setContentsMargins(0, 0, 0, 0)
        self._import_csv_btn = _button("Import CSV or JSON…", self._on_import_csv, True)
        csv.addWidget(self._import_csv_btn)
        csv.addStretch()
        pane.addWidget(self._csv_frame)
        self._gate_frame = QFrame()
        gate = QVBoxLayout(self._gate_frame)
        gate.setContentsMargins(0, 0, 0, 0)
        self._gate_note = QLineEdit()
        self._gate_note.setPlaceholderText("Optional note for this decision")
        gate.addWidget(self._gate_note)
        actions = QHBoxLayout()
        self._approve_btn = _button("Approve plan", lambda: self._on_decide_gate(True), True, "check")
        self._reject_btn = _button("Request changes", lambda: self._on_decide_gate(False))
        actions.addStretch()
        actions.addWidget(self._reject_btn)
        actions.addWidget(self._approve_btn)
        gate.addLayout(actions)
        pane.addWidget(self._gate_frame)
        for frame in (self._idea_frame, self._csv_frame, self._gate_frame):
            frame.setObjectName("workflowFields")
        scroll = QScrollArea()
        scroll.setObjectName("workflowScroll")
        scroll.setAccessibleName("Step details")
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._pane)
        self._pane.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        split.addWidget(scroll)
        split.setSizes([230, 780])
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self._status_lbl = _label("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.hide()
        root.addWidget(self._status_lbl)
        footer = QHBoxLayout()
        self._budget_lbl = _label("", "sectionhead")
        self._budget_lbl.setWordWrap(True)
        footer.addWidget(self._budget_lbl, 1)
        if settings:
            footer.addWidget(_button("Model settings", settings, symbol="settings-2"))
        self._run_btn = _button("Continue", self._on_run, True, "play")
        self._run_btn.setMinimumWidth(128)
        self._stop_btn = _button("Stop", self._on_stop)
        footer.addWidget(self._run_btn)
        footer.addWidget(self._stop_btn)
        root.addLayout(footer)
        self._step_list.currentRowChanged.connect(self._select)
        self._step_list.currentRowChanged.connect(lambda _: scroll.verticalScrollBar().setValue(0))

    def _set_status(self, message):
        self._status_lbl.setText(message)
        self._status_lbl.setVisible(bool(message))

    def state(self):
        return self._state

    def _remember(self):
        self._drafts[self._state.run_id] = (
            self._title_edit.text(), self._idea_edit.toPlainText(), self._domain.text(), self._constraints.text(),
            self._gate_note.text())

    def load_state(self, state: WorkflowState):
        if self.busy or state.workspace_id != self._workspace_id:
            raise ValueError("Cannot switch to this study.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", state.run_id) or set(state.steps) != set(STEP_ORDER):
            raise ValueError("Invalid study.")
        self._state = state
        idea = state.steps[StepId.S01_IDEA].payload
        fields = self._drafts.pop(state.run_id, (
            state.title if idea else "", idea.get("idea", ""), idea.get("domain", ""), idea.get("constraints", ""),
            ""))
        self._title_edit.setText(fields[0])
        self._idea_edit.setPlainText(fields[1])
        for widget, text in zip((self._domain, self._constraints, self._gate_note), fields[2:]):
            widget.setText(text)
        self._set_status("")
        self._refresh_ui()
        self.stateChanged.emit(state)

    def _new(self):
        if not self.busy:
            if self._state.steps[StepId.S01_IDEA].payload:
                self._remember()
            elif self._idea_edit.toPlainText().strip() or self._title_edit.text().strip():
                if QMessageBox.question(self, "New study", "Discard the unsaved idea?", QMessageBox.Yes |
                                        QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                    return
            self.load_state(self._blank())
            self._title_edit.setFocus()

    def _open(self):
        if self.busy:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Open study")
        dialog.resize(610, 440)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText("Find a study by title or run ID")
        results = QListWidget()
        buttons = QDialogButtonBox(QDialogButtonBox.Open | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        results.itemDoubleClicked.connect(dialog.accept)
        layout.addWidget(search)
        layout.addWidget(results)
        layout.addWidget(buttons)

        def refresh():
            results.clear()
            rows = self._store.list_runs(workspace_id=self._workspace_id, query=search.text(),
                                         limit=self._store.count_runs(workspace_id=self._workspace_id))
            for row in rows:
                stage = "Exported" if row.is_finished else _LABELS[STEP_ORDER.index(row.current_step)]
                item = QListWidgetItem(f"{row.title}   ·   {stage}\n{row.updated_at[:16].replace('T', ' ')} UTC   ·   {row.run_id}")
                item.setData(Qt.UserRole, row.run_id)
                results.addItem(item)
            results.setCurrentRow(0)
            buttons.button(QDialogButtonBox.Open).setEnabled(bool(rows))
        search.textChanged.connect(refresh)
        refresh()
        if dialog.exec() and results.currentItem():
            target = results.currentItem().data(Qt.UserRole)
            if self._state.steps[StepId.S01_IDEA].payload:
                self._remember()
            elif any(w.text() for w in (self._domain, self._constraints, self._title_edit)) or self._idea_edit.toPlainText():
                if QMessageBox.question(self, "Open study", "Discard the unsaved idea?", QMessageBox.Yes |
                                        QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                    return
            try:
                self.load_state(self._store.load_state(target))
            except (ValueError, sqlite3.Error, AttributeError):
                self._set_status("Could not open this study. Check the saved record.")
        dialog.deleteLater()

    def _delete(self):
        if self.busy or QMessageBox.question(
                self, "Delete study", "Remove this study and its history from SQLite? Exported files will remain.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        try:
            self._store.delete_run(self._state.run_id)
            self._drafts.pop(self._state.run_id, None)
            self.load_state(self._blank())
        except sqlite3.Error:
            self._set_status("Could not delete the study. Check profile permissions.")

    def _refresh_ui(self):
        s = self._state
        b = s.budget
        tokens = f"{b.actual_tokens:,}" if b.actual_tokens is not None else "—"
        self._budget_lbl.setText(f"{b.confirmed_http_attempts} / {b.max_requests} requests    ·    "
                                 f"{tokens} / {b.max_tokens:,} tokens"
                                 + (f"    ·    {b.reserved_requests} requests, {b.reserved_tokens:,} tokens held"
                                    if b.reserved_requests or b.reserved_tokens else ""))
        self._study.setText(s.title)
        self._study.setToolTip(f"{s.title}\n{s.run_id}")
        complete = 0
        for idx, step in enumerate(STEP_ORDER):
            rec = s.steps[step]
            done = rec.status in (StepStatus.COMPLETED, StepStatus.APPROVED)
            complete += int(done)
            badge = "✓" if done else {StepStatus.STALE: "↻", StepStatus.REJECTED: "×",
                                       StepStatus.FAILED: "!", StepStatus.WAITING_APPROVAL: "◆"}.get(
                                           rec.status, "●" if step == s.current_step else f"{idx+1:02}")
            item = self._step_list.item(idx)
            item.setText(f"{badge}    {_LABELS[idx]}")
            item.setToolTip(f"{STEP_METADATA[step].title_en} · {_STATUS[rec.status]}")
            item.setSizeHint(QSize(0, 31))
        self._progress.setText(f"Progress    {complete} / 13 steps")
        self._delete_btn.setEnabled(bool(s.steps[StepId.S01_IDEA].payload))
        self._step_list.setCurrentRow(STEP_ORDER.index(s.current_step))
        self._select()
        self._run_btn.setVisible(not self.busy)
        self._stop_btn.setVisible(self.busy)

    def _selected_step(self):
        return STEP_ORDER[self._step_list.currentRow()]

    def _show_manuscript(self):
        mode = self._view_mode.currentData()
        if not mode:
            return
        step = self._selected_step()
        draft = self._state.steps[StepId.S10_REPORT_WRITING].payload.get("markdown", "")
        review = self._state.steps[StepId.S11_REVIEW_REVISION].payload
        text = draft if step == StepId.S10_REPORT_WRITING else review.get("markdown", "")
        if mode == "raw":
            self._output_view.setPlainText(text)
        elif mode == "changes":
            changes = unified_diff(draft.splitlines(), text.splitlines(), "Draft", "Revised", lineterm="")
            self._output_view.setPlainText("\n".join(changes) or "No changes to the draft.")
        elif mode.startswith("review-"):
            self._output_view.setHtml(_details(review["reviews"][int(mode.split("-")[1])]))
        else:
            self._output_view.document().setMarkdown(text, QTextDocument.MarkdownDialectGitHub |
                                                    QTextDocument.MarkdownNoHTML)

    def _select(self):
        step = self._selected_step()
        s = self._state
        rec = s.steps[step]
        meta = STEP_METADATA[step]
        phase = _PHASES[list(type(meta.phase)).index(meta.phase)]
        self._phase.setText(f"{phase.upper()}     /     STEP {meta.number:02}     ·     {_STATUS[rec.status]}")
        self._step_header.setText(meta.title_en.replace("&", "and"))
        idea = step == StepId.S01_IDEA
        waiting = step in GATE_STEPS and rec.status == StepStatus.WAITING_APPROVAL and step == s.current_step
        self._idea_frame.setVisible(idea)
        self._output_view.setVisible(not idea)
        self._edit_btn.setVisible(step in PLAN_STEPS[1:] and bool(rec.payload) and can_enter_step(s, step)[0])
        self._csv_frame.setVisible(step == StepId.S08_EXECUTION and can_enter_step(s, step)[0])
        self._gate_frame.setVisible(waiting)
        manuscript = step in (StepId.S10_REPORT_WRITING, StepId.S11_REVIEW_REVISION) and bool(
            rec.payload.get("markdown"))
        self._view_mode.setVisible(manuscript)
        self._run_btn.setEnabled(step != s.current_step or not s.is_finished())
        if step != s.current_step:
            self._run_btn.setText("Go to current step")
        elif step == StepId.S01_IDEA:
            self._run_btn.setText("Review and start…")
        elif step == StepId.S13_EXPORT:
            self._run_btn.setText("Exported" if s.is_finished() else "Export report")
        elif step == StepId.S09_STATISTICS:
            self._run_btn.setText("Analyze locally")
        elif waiting or step == StepId.S08_EXECUTION:
            self._run_btn.setEnabled(False)
            self._run_btn.setText("Awaiting review" if waiting else "Awaiting data")
        else:
            self._run_btn.setText("Continue…")
        if idea:
            return
        view = self._output_view
        if waiting:
            plan = step == StepId.S07_USER_APPROVAL
            self._approve_btn.setText("Approve plan" if plan else "Sign off")
            self._approve_btn.setEnabled(can_enter_step(s, step)[0])
            self._reject_btn.setEnabled(plan or s.revision_round < s.max_revision_rounds)
            digest = compute_plan_hash(s) if plan else compute_manuscript_hash(s)
            b = s.budget
            body = (f"<b>{'plan' if plan else 'manuscript'}_sha256</b><br><code>{digest}</code>"
                    f"<p>{escape(self._budget_lbl.text())}</p>")
            if plan:
                body += (f"<p>Next, import CSV or JSON for local analysis. Writing and review use up to "
                         f"{6 + 3 * s.max_revision_rounds} model requests within the remaining budget "
                         f"of {max(0,b.max_requests-b.confirmed_http_attempts-b.reserved_requests)} requests. "
                         "You will be asked before sending the title, idea, included papers, plan, statistics, "
                         "draft and feedback to OpenRouter.</p>")
                for key in PLAN_STEPS:
                    body += f"<hr><h3>{STEP_METADATA[key].number:02}   {escape(_LABELS[STEP_ORDER.index(key)])}</h3>"
                    body += _details(s.steps[key].payload)
            else:
                body += "<p>Review the exact draft below. Sign-off enables local export only.</p>"
                body += "<p>" + escape(s.steps[StepId.S11_REVIEW_REVISION].payload["markdown"]).replace("\n", "<br>") + "</p>"
            view.setHtml(body)
        elif step in GATE_STEPS and step in s.approvals:
            view.setHtml(_details(s.approvals[step].model_dump()))
        elif rec.status == StepStatus.FAILED:
            view.setPlainText(f"{rec.error_message}\nReview this step and continue to retry.")
        elif step == StepId.S03_LITERATURE and rec.payload:
            p = rec.payload
            kept = len(p["included_titles"])
            view.setHtml(f"<h3>PRISMA screening</h3><p>{len(p['papers'])} found   ·   "
                         f"{len(p['papers'])-kept} excluded   ·   {kept} included</p>"
                         + _details({k:v for k,v in p.items() if k != "total_found"})
                         + "".join(f"<hr>{_details(paper)}" for paper in p["papers"]))
        elif step == StepId.S08_EXECUTION and (not rec.payload or rec.status == StepStatus.STALE):
            view.setPlainText("Preview up to 10 rows and choose the columns to import. "
                              "Use a UTF-8 CSV with headers or a JSON array of objects (up to 4 MiB)."
                              if can_enter_step(s, step)[0] else "Approve the plan in step 07 to import your results.")
        elif step == StepId.S08_EXECUTION or (step == StepId.S09_STATISTICS and step == s.current_step):
            source = s.steps[StepId.S08_EXECUTION].payload
            view.setHtml(f"<h3>{len(source.get('rows', [])):,} observations</h3>" +
                         _details({k:v for k,v in source.items() if k != "rows"}))
        elif step == StepId.S13_EXPORT and s.is_finished():
            view.setPlainText(f"Report exported to\n{rec.artifact_path}\n\n" + "\n".join(rec.payload["files"]))
        elif manuscript:
            with QSignalBlocker(self._view_mode):
                self._view_mode.clear()
                self._view_mode.addItem("Manuscript", "preview")
                self._view_mode.addItem("Markdown source", "raw")
                if step == StepId.S11_REVIEW_REVISION:
                    self._view_mode.addItem("Changes from step 10", "changes")
                    for i, review in enumerate(rec.payload.get("reviews", [])):
                        self._view_mode.addItem(f"Review {i+1}   ·   {review['score']:g}/10", f"review-{i}")
            self._show_manuscript()
        elif rec.payload.get("tables_markdown"):
            view.document().setMarkdown(rec.payload["tables_markdown"], QTextDocument.MarkdownDialectGitHub |
                                        QTextDocument.MarkdownNoHTML)
        elif rec.payload:
            decision = s.approvals.get(StepId.S07_USER_APPROVAL)
            note = ""
            if step == StepId.S05_HYPOTHESIS_METHOD and decision and decision.decision == "rejected":
                note = f"<p><b>Changes requested</b><br>{escape(decision.reviewer_note)}</p>"
            view.setHtml(note + _details(rec.payload))
        elif step == s.current_step and step in PLAN_STEPS:
            remaining = 7 - meta.number
            view.setHtml(f"<h3>Ready for {_LABELS[meta.number-1].lower()}</h3>"
                         f"<p>Continue to run {remaining} step{'s' if remaining > 1 else ''} "
                         "and pause for plan review at step 07.</p>"
                         "<hr>" + _details(s.steps[STEP_ORDER[meta.number-2]].payload))
        elif step == s.current_step:
            view.setPlainText("Ready for local export." if step == StepId.S13_EXPORT else
                              "Continue to run this step and pause for final review.")
        else:
            view.setPlainText(f"Complete step {meta.number-1:02} to unlock this step.")

    def _engine(self, state, config=None, search=None):
        transport = self._transport
        if config and self._base and not transport:
            transport = DesktopTransport(config, self._stop_event.is_set, self._check_workspace)
        router = LLMRouter(config or self._router_config, budget=state.budget, transport=transport,
                           should_stop=self._stop_event.is_set)
        engine = ResearchFlowEngine(router=router, store=self._store,
                                    run_dir=self._run_root / state.run_id, search_fn=search,
                                    on_progress=lambda step, text: self._worker.progress.emit(step, text))
        if isinstance(transport, DesktopTransport):
            transport.engine = weakref.proxy(engine)
        return engine

    def _check_workspace(self):
        if self._base and workspace.active_base() != self._base:
            raise RouterError("The workspace changed. Reopen this study.")

    def _change(self, fn):
        if self.busy:
            return False
        try:
            self._check_workspace()
            updated = fn(self._engine(self._state))
            self.load_state(updated)
            return True
        except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
            self._set_status(str(exc) if isinstance(exc, (ValueError, RouterError))
                             else "Cannot save this change. Check the file and profile permissions.")
            return False

    def _on_save_idea(self):
        text = self._idea_edit.toPlainText().strip()
        title = self._title_edit.text().strip() or " ".join(text.split())[:80]
        data = dict(idea=text, domain=self._domain.text().strip(), constraints=self._constraints.text().strip())
        old = self._state.steps[StepId.S01_IDEA].payload
        if not text:
            self._set_status("Enter a research question first.")
            return False
        if old and all(old.get(k) == v for k, v in data.items()) and self._state.title == title:
            self._refresh_ui()
            return True
        if old and not self._confirm_edit():
            return False
        state = self._state.model_copy(deep=True)
        state.title = title
        return self._change(lambda engine: engine.submit_idea(state, idea_text=text,
                            domain=data["domain"], constraints=data["constraints"]))

    def _confirm_edit(self):
        return QMessageBox.question(self, "Update study",
            "Saving changes invalidates later results and approvals. Continue?",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes

    def _edit(self):
        step = self._selected_step()
        data = self._state.steps[step].payload
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit " + _LABELS[STEP_ORDER.index(step)].lower())
        dialog.resize(650, 510)
        layout = QVBoxLayout(dialog)
        layout.addWidget(_label("Use one entry per line for lists. Saving changes resets later steps and approvals."))
        form = QFormLayout()
        layout.addLayout(form, 1)
        fields = {}
        for key, value in data.items():
            if key in ("total_found", "queries_used", "papers", "excluded_reasons"):
                continue
            if key == "included_titles":
                field = QListWidget()
                for paper in data["papers"]:
                    item = QListWidgetItem(paper["title"])
                    item.setCheckState(Qt.Checked if paper["title"] in value else Qt.Unchecked)
                    field.addItem(item)
            elif isinstance(value, (float, int)):
                field = QLineEdit(str(value))
            else:
                field = QPlainTextEdit("\n".join(value) if isinstance(value, list) else str(value))
                field.setTabChangesFocus(True)
            fields[key] = field
            form.addRow(_field(key), field)
        error = _label("")
        error.setWordWrap(True)
        layout.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        buttons.rejected.connect(dialog.reject)

        def save():
            result = {k:v for k,v in data.items() if k != "papers"}
            for key, field in fields.items():
                if isinstance(field, QListWidget):
                    result[key] = [field.item(i).text() for i in range(field.count())
                                   if field.item(i).checkState() == Qt.Checked]
                elif isinstance(field, QLineEdit):
                    result[key] = field.text()
                else:
                    text = field.toPlainText().strip()
                    result[key] = [t.strip() for t in text.splitlines() if t.strip()] if isinstance(
                        data[key], list) else text
            if self._change(lambda engine: engine.edit_plan(self._state, step, result)):
                dialog.accept()
            else:
                error.setText("Check required fields, scores (0–10) and list entries.")
        buttons.accepted.connect(save)
        dialog.exec()
        dialog.deleteLater()

    def _on_import_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select results", "", "Results (*.csv *.json)")
        if not path:
            return
        try:
            dialog = ImportDialog(*read_table(path), self)
        except (OSError, ValueError, csv.Error, RecursionError) as exc:
            self._set_status(str(exc) if isinstance(exc, ValueError) else "Cannot read this table.")
            return
        if dialog.exec() and (self._state.current_step == StepId.S08_EXECUTION or self._confirm_edit()):
            self._change(lambda engine: engine.submit_results(self._state, **dialog.selection()))
        dialog.deleteLater()

    def _on_decide_gate(self, approved):
        step = self._selected_step()
        if step in GATE_STEPS:
            self._change(lambda engine: engine.approve_gate(self._state, step, approved=approved,
                                                            note=self._gate_note.text()))

    def _on_run(self):
        if self.busy:
            return
        if self._selected_step() != self._state.current_step:
            self._step_list.setCurrentRow(STEP_ORDER.index(self._state.current_step))
            return
        if self._state.current_step == StepId.S01_IDEA and not self._on_save_idea():
            return
        state = self._state.model_copy(deep=True)
        step = state.current_step
        if step in GATE_STEPS or step == StepId.S08_EXECUTION or state.is_finished():
            return
        self._stop_event.clear()
        config = None
        search = self._search_fn
        try:
            self._check_workspace()
            if step not in (StepId.S09_STATISTICS, StepId.S13_EXPORT) and self._base:
                config = settings_config()
                state.budget.max_requests = config.max_requests
                state.budget.max_tokens = config.max_tokens
                if step in PLAN_STEPS:
                    scope = "Study title, idea, domain, constraints, literature, analysis, design and any plan revision note."
                else:
                    scope = "Title, idea, included papers, plan, statistics, draft and feedback."
                if STEP_ORDER.index(step) <= 2 and search is None:
                    idea = state.steps[StepId.S01_IDEA].payload["idea"]
                    search = LiteratureSearch(idea, self._stop_event.is_set, self._check_workspace)
                    scope += ("\n\nOpenAlex, Crossref and arXiv fallback · up to 6 searches in 90 seconds\n"
                              + "\n".join(search.planned))
                box = QMessageBox(self)
                box.setWindowTitle("Review external requests")
                box.setTextFormat(Qt.PlainText)
                box.setText(f"OpenRouter · {state.title}\nScreening: {config.cheap_model}\n"
                            f"Design and writing: {config.strong_model}\n"
                            f"Study limits: {config.max_requests} requests · {config.max_tokens:,} tokens\n\n{scope}")
                box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
                box.button(QMessageBox.Yes).setText("Start")
                box.setDefaultButton(QMessageBox.Cancel)
                if box.exec() != QMessageBox.Yes:
                    return
            engine = self._engine(state, config, search)
        except (ValueError, RuntimeError, OSError) as exc:
            self._set_status(str(exc) if isinstance(exc, (ValueError, RouterError))
                             else "Check your profile and credentials in Settings.")
            return
        self._worker = _WorkflowWorker(engine, state, self)
        self._worker.progress.connect(self._progress_step)
        self._worker.finished.connect(self._finished)
        self._set_busy(True)
        self._set_status("Starting…")
        self._worker.start()

    def _set_busy(self, busy):
        for widget in (self._new_btn, self._open_btn, self._delete_btn, self._step_list, self._pane):
            widget.setEnabled(not busy)
        self._run_btn.setVisible(not busy)
        self._stop_btn.setVisible(busy)
        self._stop_btn.setEnabled(busy)

    def _progress_step(self, step, message):
        if self.busy and not self._stop_event.is_set():
            self._step_list.setCurrentRow(STEP_ORDER.index(step))
            self._output_view.setPlainText(message)
            self._set_status(f"Step {STEP_METADATA[step].number:02}   ·   {message}")

    def _on_stop(self):
        self._stop_event.set()
        self._stop_btn.setEnabled(False)
        self._set_status("Stopping and saving progress…")

    def _finished(self):
        worker, self._worker = self._worker, None
        worker.deleteLater()
        self._set_busy(False)
        self.load_state(worker.state)
        if self._stop_event.is_set():
            self._set_status("Stopped. Review the last checkpoint before continuing.")
        elif worker.error:
            self._set_status(worker.error)

    def can_close(self, close):
        if not self.busy:
            return True
        if not self._closing:
            self._closing = True
            self._worker.finished.connect(close)
            self._on_stop()
        return False

    def closeEvent(self, event):
        if not self.can_close(self.close):
            event.ignore()
        else:
            super().closeEvent(event)
