"""Plan, observe and review the bounded Related Work pilot inside Research Studio."""
from __future__ import annotations

from datetime import datetime
from html import escape
from threading import Event
import csv
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QScrollArea, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)

from . import agent_pilot as pilot, bounded_agent as agent
from .research_project import read_bytes, unlinked
from .run_coordinator import RunCoordinator
from .ui_design import SLATE, configure_labs_tool_scroll

ERRORS = (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, csv.Error)
REASONS = {
    "user_stopped": "Stopped. Completed steps are saved.",
    "user_paused": "Paused after the last completed step.",
    "interrupted": "Interrupted. Resume from the last completed step.",
    "source_changed": "A source changed. Prepare a new plan.",
    "project_changed": "Project changed. Return to Research plan to refresh the inputs.",
    "draft_changed": "Draft changed. Review the edited copy separately.",
    "consent_revoked": "Sharing is no longer valid. Review permissions in Materials.",
    "permission_scope_changed": "The account or sharing settings changed. Recheck permissions.",
    "workspace_changed": "Return to the original workspace.",
    "token_limit_reached": "The next request exceeds the remaining token budget.",
    "time_limit_reached": "The active time limit was reached.",
    "request_limit_reached": "No requests remain for this pilot.",
    "retry_limit_reached": "The step reached its retry limit.",
    "daily_quota_exhausted": "Daily quota reached. Resume when more requests are available.",
    "network_unavailable": "No connection. Resume when the network is available.",
    "model_busy": "The selected free model is busy. Wait before resuming.",
    "model_unavailable": "The free model is unavailable. Wait or prepare a new plan.",
    "invalid_content_or_context": "Review the content or select less text for this model.",
    "ambiguous_prior_dispatch": "The last request is unconfirmed.",
    "invalid_model_response": "The model did not return a usable response.",
}
STEP_LABELS = {"extract_findings": "Select excerpts", "build_matrix": "Compare evidence",
               "draft_related_work": "Draft Related Work", "local_check": "Check citations and units"}


def _amounts(state):
    caps = state["plan"]["limits"]
    parts = [f"{len(state['completed_steps'])} of 4 steps"]
    if state["plan"]["recipient"]:
        receipts = state.get("production_budget", {}).get("receipts", [])
        http = sum(r["settled"] for r in receipts)
        known = sum(r["actual_tokens"] for r in receipts if r["usage_complete"])
        held = sum(r["reserved_tokens"] for r in receipts if not r["usage_complete"])
        parts.extend([f"{http} of {caps['max_requests']} sent", f"{known:,} known tokens"])
        if held:
            parts.append(f"{held:,} held")
    parts.append(f"{int(state['elapsed_seconds'])} s")
    return "   ·   ".join(parts)


def _plan_text(state):
    plan = state["plan"]
    caps = plan["limits"]
    rows = [f'<h3>{escape(plan["goal"])}</h3>']
    if plan.get("project"):
        rows.append(f'<p>Project &nbsp; · &nbsp; {escape(plan["project"]["path"])}</p>')
    if plan["recipient"]:
        rows.extend([
            f'<p>OpenRouter &nbsp; · &nbsp; {escape(plan["model"])}</p>',
            f'<p>{caps["max_requests"]} requests &nbsp; · &nbsp; {caps["max_tokens"]:,} tokens'
            f' &nbsp; · &nbsp; {caps["max_seconds"]} s &nbsp; · &nbsp; {caps["max_revision_rounds"]} revisions'
            f' &nbsp; · &nbsp; {caps["max_retries_per_step"]} retry per step</p>',
        ])
    else:
        rows.append("<p>On this device &nbsp; · &nbsp; Quotations only &nbsp; · &nbsp; No model calls</p>")
    rows.append('<table width="100%" cellspacing="0" cellpadding="5">')
    for index, step in enumerate(plan["steps"], 1):
        sid = step["step_id"]
        mark = "Done" if sid in state["completed_steps"] else "Active" if (
            sid == state["active_step"] and state["status"] == "running") else str(index)
        explanation = step["done_criteria"]
        if not plan["recipient"] and sid == "build_matrix":
            explanation = "Group quotations by source for human comparison."
        rows.append(
            f'<tr><td width="8%" style="color:{SLATE["accent"]}">{mark}</td>'
            f'<td width="35%">{STEP_LABELS[sid]}</td><td>{escape(explanation)}</td></tr>')
    rows.append("</table>")
    rows.append('<p>Selected files &nbsp; · &nbsp; No web search</p>')
    for i, path in enumerate(pilot.source_paths(plan), 1):
        digest = plan["source_hashes"][f"S{i}:{path}"]
        rows.append(f'<div>[{i}] &nbsp; {escape(path)} &nbsp; '
                    f'<span style="color:{SLATE["muted"]}">{digest[:12]}</span></div>')
    rows.append("<p>Stop on changed sources, lost access or exhausted limits. All changes require review.</p>")
    if state["open_questions"]:
        rows.append("<p><b>Open questions</b></p>")
        rows.extend(f"<p>• {escape(s)}</p>" for s in dict.fromkeys(state["open_questions"]))
    if state["decisions"]:
        rows.append("<p><b>Decisions</b></p>")
        for decision in state["decisions"]:
            if decision["action"] == "approve_plan":
                action = "Plan approved"
            elif decision["action"] == "resolve_ambiguous_step":
                step = STEP_LABELS.get(decision["step_id"], "Previous step")
                action = step + (" · Marked completed" if decision["already_completed"] else " · Retry allowed")
            else:
                continue
            rows.append(f'<div>{action} · {escape(decision["reviewer"])} · {escape(decision["decided_at"])}</div>')
        rows.append(f'<p>Revisions used · {state["revision_rounds"]} &nbsp; '
                    f'Retries used · {sum(state["step_retries"].values())}</p>')
    return "".join(rows)


def confirm_session(parent, approval):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Review the selected excerpts")
    dialog.resize(680, 510)
    layout = QVBoxLayout(dialog)
    label = QLabel(
        f"OpenRouter   ·   {approval.model}\nUp to {approval.requests_left} requests"
        f"   ·   {approval.tokens_left:,} tokens   ·   {int(approval.seconds_left)} s remaining")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    layout.addWidget(label)
    scope = QLabel("The agent may use these excerpts, its comparison and its draft to write or revise "
                   "Related Work. It cannot search the web, add files or edit your manuscript.")
    scope.setWordWrap(True)
    layout.addWidget(scope)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setAccessibleName("Question and excerpts allowed for this session")
    details.setPlainText(approval.question + "\n\n" + "\n\n".join(
        f"{r['id']}  ·  {r['scope'].replace('_', ' ')}\n{r['quote']}" for r in json.loads(approval.excerpts)))
    layout.addWidget(details, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
    start = buttons.addButton("Approve and run", QDialogButtonBox.AcceptRole)
    start.setObjectName("primary")
    start.setAutoDefault(False)
    buttons.button(QDialogButtonBox.Cancel).setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    answer = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    return answer


def _number(name, low, high, initial, step=1):
    widget = QSpinBox()
    widget.setAccessibleName(name)
    widget.setRange(low, high)
    widget.setValue(initial)
    widget.setSingleStep(step)
    widget.setGroupSeparatorShown(True)
    return widget


def _button(label, fn):
    btn = QPushButton(label)
    btn.clicked.connect(fn)
    return btn


class PilotUi:
    """ResearchStudioPanel mixin. The worker receives paths and approvals, never Qt widgets."""

    def _build_agent_tab(self):
        page = QWidget()
        panel = QVBoxLayout(page)
        panel.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setSpacing(8)
        self._pilot_pause = Event()
        self._pilot_running = False
        self._pilot_view = None
        self.pilot_project = None
        self.prepare_project_draft = None
        self.tasks.progress.connect(self._observe_agent)
        top = QHBoxLayout()
        self.a_mode = QComboBox()
        self.a_mode.setAccessibleName("Pilot mode")
        self.a_mode.addItem("Local extracts", False)
        self.a_mode.addItem("AI synthesis", True)
        top.addWidget(self.a_mode)
        self.a_reviewer = QLineEdit("researcher")
        self.a_reviewer.setAccessibleName("Approver")
        self.a_reviewer.setPlaceholderText("Your name")
        self.a_reviewer.setMaxLength(120)
        top.addWidget(QLabel("Approver"))
        top.addWidget(self.a_reviewer, 1)
        self.btn_a_saved = QPushButton("Saved")
        self.a_saved = QMenu(self.btn_a_saved)
        self.a_saved.aboutToShow.connect(self._saved_pilots)
        self.btn_a_saved.setMenu(self.a_saved)
        top.addWidget(self.btn_a_saved)
        self.btn_find_papers = QPushButton("Find papers")
        self.btn_find_papers.setToolTip("Open a separate search for the saved project.")
        top.addWidget(self.btn_find_papers)
        layout.addLayout(top)

        self.a_form = QWidget()
        form = QFormLayout(self.a_form)
        form.setContentsMargins(0, 0, 0, 0)
        self.a_goal = QLineEdit("Synthesize approved sources into a Related Work draft")
        self.a_goal.setMaxLength(1600)
        self.a_goal.setAccessibleName("Question")
        form.addRow("Question", self.a_goal)
        self.a_sources = QLineEdit()
        self.a_sources.setPlaceholderText("Choose up to 10 sources in citation order")
        self._file_row(form, "Sources", self.a_sources, sources=True)
        layout.addWidget(self.a_form)
        self.a_limits = QWidget()
        caprow = QHBoxLayout(self.a_limits)
        caprow.setContentsMargins(0, 0, 0, 0)
        self.a_max_req = _number("Requests", 1, 20, 20)
        self.a_max_tok = _number("Tokens", 1000, 1_000_000, 100_000, 10000)
        self.a_max_sec = _number("Seconds", 60, 1800, 1800, 60)
        self.a_rounds = _number("Revisions", 0, 2, 2)
        for label, spin in (("Requests", self.a_max_req), ("Tokens", self.a_max_tok),
                            ("Seconds", self.a_max_sec), ("Revisions", self.a_rounds)):
            caprow.addWidget(QLabel(label))
            caprow.addWidget(spin, 1)
        layout.addWidget(self.a_limits)
        self.a_status = QLabel()
        self.a_status.setObjectName("hint")
        self.a_status.setWordWrap(True)
        self.a_status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.a_status)

        self.a_pages = QTabWidget()
        self.a_pages.setDocumentMode(True)
        self.a_pages.tabBar().setDrawBase(False)
        self.a_pages.tabBar().setAutoHide(True)
        self.a_plan_out = QTextBrowser()
        self.a_plan_out.setOpenLinks(False)
        self.a_plan_out.setOpenExternalLinks(False)
        self.a_plan_out.setAccessibleName("Plan and decisions")
        self.a_plan_out.setPlaceholderText("Choose your sources, then preview the steps and limits.")
        self.a_pages.addTab(self.a_plan_out, "Plan")
        evidence = QSplitter(Qt.Vertical)
        self.a_matrix = QTableWidget(0, 3)
        self.a_matrix.setHorizontalHeaderLabels(["Relation", "Sources", "Finding"])
        self.a_matrix.verticalHeader().hide()
        self.a_matrix.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.a_matrix.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.a_matrix.setSelectionMode(QAbstractItemView.SingleSelection)
        self.a_matrix.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.a_matrix.currentCellChanged.connect(self._pilot_evidence)
        self.a_excerpts = QPlainTextEdit()
        self.a_excerpts.setAccessibleName("Source locations and exact quotations")
        self.a_excerpts.setReadOnly(True)
        evidence.addWidget(self.a_matrix)
        evidence.addWidget(self.a_excerpts)
        evidence.setChildrenCollapsible(False)
        self.a_pages.addTab(evidence, "Evidence")
        self.a_draft = QPlainTextEdit()
        self.a_draft.setReadOnly(True)
        self.a_draft.setAccessibleName("Proposed Related Work section")
        self.a_pages.addTab(self.a_draft, "Draft")
        layout.addWidget(self.a_pages, 1)

        action = QHBoxLayout()
        self.btn_a_stop = _button("Reset", self.reset_pilot)
        self.btn_a_stop.setToolTip("Close the plan. Saved work remains available.")
        self.btn_a_pause = _button("Pause", self._pause_agent)
        self.btn_a_cancel = _button("Stop", self.tasks.cancel)
        self.btn_a_resolve = _button("Resolve request…", self._resolve_request)
        self.btn_a_reviewer = _button("Open in Reviewer", self._review_agent)
        self.btn_a_propose = _button("Propose in Writing", self._propose_agent)
        self.btn_a_plan = _button("Preview plan", self._build_agent_plan)
        self.btn_a_approve = _button("Approve plan", self._approve_agent_plan)
        self.btn_a_run = _button("Run", self._run_agent)
        action.addWidget(self.btn_a_stop)
        self.a_usage = QLabel()
        self.a_usage.setWordWrap(True)
        self.a_usage.setObjectName("hint")
        action.addWidget(self.a_usage, 1)
        for btn in (self.btn_a_pause, self.btn_a_cancel, self.btn_a_resolve, self.btn_a_propose,
                    self.btn_a_reviewer, self.btn_a_plan, self.btn_a_approve, self.btn_a_run):
            action.addWidget(btn)
        for btn in (self.btn_a_plan, self.btn_a_approve, self.btn_a_run, self.btn_a_reviewer):
            btn.setObjectName("primary")
        configure_labs_tool_scroll(scroll, body, "Agent pilot")
        panel.addWidget(scroll, 1)
        action.setContentsMargins(10, 0, 10, 6)
        panel.addLayout(action)

        for field in (self.a_goal, self.a_sources, self.a_reviewer):
            field.textChanged.connect(self._clear_plan)
        for spin in (self.a_max_req, self.a_max_tok, self.a_max_sec, self.a_rounds):
            spin.valueChanged.connect(self._clear_plan)
        self.a_mode.currentIndexChanged.connect(self._clear_plan)
        return page

    def reset_pilot(self):
        if self.tasks.worker is not None:
            return
        self.pilot_project = None
        self.a_sources.clear()
        self.a_goal.setText("Synthesize approved sources into a Related Work draft")
        self.a_mode.setCurrentIndex(0)
        self._clear_plan()
        self.pilotContextChanged.emit()

    def start_project_pilot(self, ref, project):
        """Pre-fill only references. Never infer consent from a project's attachments."""
        from .research_studio_ui import _format_paths
        if self.tasks.worker is not None or self.external_busy:
            raise RuntimeError("Wait for the current task to finish.")
        if self.pilot_project == ref and self._agent_plan:
            return
        self.pilot_project = ref
        self.a_mode.setCurrentIndex(0)
        self.a_goal.setText(project["question"])
        self.a_sources.setText(_format_paths(list(dict.fromkeys(
            m["path"] for m in project["materials"] if m["role"] == "reference"))))
        self._clear_plan()
        self.pilotContextChanged.emit()

    def _clear_plan(self):
        self._agent_runner = self._agent_plan = self._pilot_view = None
        self._pilot_running = False
        self.a_plan_out.clear()
        self.a_matrix.setRowCount(0)
        self.a_excerpts.clear()
        self.a_draft.clear()
        self.a_pages.setCurrentIndex(0)
        self.a_pages.setTabVisible(1, False)
        self.a_pages.setTabVisible(2, False)
        self.a_usage.clear()
        if self.pilot_project:
            self.a_status.setText(f'{self.pilot_project["path"]}   ·   Check the question and source order. '
                                  'Preview creates a separate plan. Your draft stays unchanged.')
        else:
            self.a_status.setText("No plan created.")
        self._sync_agent_buttons()

    def _sync_agent_buttons(self):
        state = self._pilot_view or {}
        status = state.get("status")
        running = self._pilot_running and self.tasks.worker is not None
        idle = self.tasks.worker is None and not self.external_busy
        approved = state.get("plan", {}).get("approved", False)
        review = status == "awaiting_review"
        resolve = bool(state.get("ambiguous_step")) and status == "paused"
        self.a_form.setVisible(not approved)
        self.a_limits.setVisible(not approved and bool(self.a_mode.currentData()))
        for widget in (self.a_mode, self.a_reviewer, self.a_form, self.a_limits):
            widget.setEnabled(idle and not approved)
        self.btn_a_saved.setEnabled(idle)
        self.btn_find_papers.setEnabled(idle)
        self.btn_a_stop.setVisible(bool((status or self.pilot_project) and not running))
        self.btn_a_stop.setEnabled(bool(idle and (status or self.pilot_project)))
        self.btn_a_pause.setVisible(running)
        self.btn_a_cancel.setVisible(running)
        self.btn_a_run.setText(("Resume" if status == "paused" else "Run")
                               + ("…" if state.get("plan", {}).get("recipient") else ""))
        for btn, shown in ((self.btn_a_plan, not status), (self.btn_a_approve, bool(status and not approved)),
                           (self.btn_a_run, approved and not resolve and status in {"ready", "paused"}),
                           (self.btn_a_resolve, resolve), (self.btn_a_reviewer, review), (self.btn_a_propose, review)):
            btn.setVisible(shown and not running)
            btn.setEnabled(idle and shown and not running)

    def _saved_pilots(self):
        self.a_saved.clear()
        try:
            ids = pilot.list_plans(self._base) if self._base else []
        except ERRORS as exc:
            self.a_status.setText(str(exc))
            ids = []
        if not ids:
            self.a_saved.addAction("No saved pilots").setEnabled(False)
        for plan_id in ids:
            try:
                directory = pilot.plan_dir(self._base, plan_id)
                date = datetime.fromtimestamp(unlinked(directory, agent.AGENT_STATE_FILE).stat().st_mtime)
                label = date.strftime("%d %b  %H:%M") + "   ·   " + plan_id[5:]
            except ERRORS:
                continue
            self.a_saved.addAction(label, lambda checked=False, sid=plan_id: self._open_pilot(sid))

    def _open_pilot(self, plan_id):
        from .research_studio_ui import _format_paths
        if not self._base or self.tasks.worker is not None:
            return
        try:
            runner = pilot.reopen(self._base, plan_id)
            state = runner.state
            plan = state["plan"]
            self._clear_plan()
            self.a_goal.setText(plan["goal"])
            self.a_sources.setText(_format_paths(pilot.source_paths(plan)))
            self.a_mode.setCurrentIndex(int(bool(plan["recipient"])))
            for key, spin in (("max_requests", self.a_max_req), ("max_tokens", self.a_max_tok),
                              ("max_seconds", self.a_max_sec), ("max_revision_rounds", self.a_rounds)):
                spin.setValue(plan["limits"][key])
            approval = next((d for d in state["decisions"] if d["action"] == "approve_plan"), None)
            if approval:
                self.a_reviewer.setText(approval["reviewer"])
            self._agent_runner = runner
            self.pilot_project = plan.get("project")
            self._show_agent(state)
            self.pilotContextChanged.emit()
        except ERRORS as exc:
            self.reset_pilot()
            self.a_status.setText(f"Cannot reopen · {exc}")

    def _build_agent_plan(self):
        from .research_studio_ui import _paths
        self._clear_plan()
        if self._base is None:
            self.a_status.setText("Select a workspace first.")
            return
        try:
            use_model = bool(self.a_mode.currentData())
            if use_model and self._recipient() != "openrouter":
                raise PermissionError("Select OpenRouter to use an approved free model.")
            limits = agent.AgentLimits(max_requests=self.a_max_req.value(), max_tokens=self.a_max_tok.value(),
                                       max_seconds=self.a_max_sec.value(), max_revision_rounds=self.a_rounds.value())
            self._agent_runner = pilot.create(
                self._base, self.a_goal.text().strip(), _paths(self.a_sources.text()), limits,
                use_model=use_model, project=self.pilot_project)
            self._show_agent(self._agent_runner.state)
        except ERRORS as exc:
            self.a_status.setText(f"Cannot prepare the plan · {exc}")

    def _approve_agent_plan(self):
        if self._agent_runner is None:
            return
        try:
            self._show_agent(self._agent_runner.approve_plan(reviewer=self.a_reviewer.text().strip()))
        except ERRORS as exc:
            self._clear_plan()
            self.a_status.setText(f"Approval failed · {exc}")

    def _show_agent(self, state):
        self._pilot_view = state
        self._agent_plan = state["plan"]
        self.a_plan_out.setHtml(_plan_text(state))
        self.a_usage.setText(_amounts(state))
        outputs = state["step_outputs"]
        if "build_matrix" in outputs:
            self._matrix_table(outputs)
        status = state["status"]
        if status == "awaiting_plan_approval":
            message = "Awaiting approval"
        elif status == "ready":
            message = "Ready to run"
        elif status == "awaiting_review":
            info = outputs["local_check"]
            issues, questions = info["issues_count"], len(state["open_questions"])
            message = (f"Ready for review   ·   {issues} local issue{'s' if issues != 1 else ''}"
                       f"   ·   {questions} open question{'s' if questions != 1 else ''}")
            path, _, draft = pilot.review_files(self._base, self._agent_runner)
            self.a_draft.setPlainText(draft)
            self.a_draft.setToolTip(path)
            self.a_pages.setTabVisible(2, True)
            self.a_pages.setCurrentIndex(2)
        else:
            reason = state["stop_reason"]
            message = REASONS.get(reason, reason.replace("_", " ").capitalize())
            if state["ambiguous_step"] and reason != "ambiguous_prior_dispatch":
                message += " A request is unconfirmed."
        self.a_status.setText(message)
        self._sync_agent_buttons()

    def _matrix_table(self, outputs):
        rows = outputs["build_matrix"]["rows"]
        quotes = {r["id"]: r for r in outputs["extract_findings"]["excerpts"]}
        self.a_matrix.setRowCount(0)
        for n, row in enumerate(rows):
            self.a_matrix.insertRow(n)
            ids = list(dict.fromkeys(quotes[key]["source_id"] for key in row["evidence"]))
            for col, text in enumerate((row["relation"].capitalize(), ", ".join(ids), row["finding"])):
                item = QTableWidgetItem(text)
                self.a_matrix.setItem(n, col, item)
        self.a_matrix.resizeRowsToContents()
        self.a_pages.setTabVisible(1, True)
        self.a_matrix.setCurrentCell(0, 0)
        self._pilot_evidence()

    def _pilot_evidence(self, *_):
        row = self.a_matrix.currentRow()
        if row < 0 or not self._pilot_view:
            return
        outputs = self._pilot_view["step_outputs"]
        ids = outputs["build_matrix"]["rows"][row]["evidence"]
        quotes = outputs["extract_findings"]["excerpts"]
        sources = {s["source_id"]: s for s in outputs["extract_findings"]["sources"]}
        text = []
        for entry in quotes:
            if entry["id"] not in ids:
                continue
            src = sources[entry["source_id"]]
            loc = f"page {entry['page']}" if entry["page"] else f"line {entry['line']}"
            text.append(f"{entry['id']}   ·   {src['path']}   ·   {loc}   ·   {src['sha256'][:12]}\n"
                        + entry["quote"])
        self.a_excerpts.setPlainText("\n\n".join(text))

    def _pause_agent(self):
        self._pilot_pause.set()
        self.btn_a_pause.setEnabled(False)
        self.a_status.setText("Pausing after the current request…")

    def _observe_agent(self, message):
        if not self._pilot_running or not self.tasks.can_deliver() or not isinstance(message, dict):
            return
        if message.get("plan", {}).get("plan_id") != (self._agent_plan or {}).get("plan_id"):
            return
        if message["status"] == "running":
            # Only consume the worker's snapshot. Never read an in-flight draft
            # or disrupt a source selection while a later step is pending.
            previous = self._pilot_view or {}
            self._pilot_view = message
            if previous.get("active_step") != message["active_step"]:
                bar = self.a_plan_out.verticalScrollBar()
                offset = bar.value()
                self.a_plan_out.setHtml(_plan_text(message))
                bar.setValue(offset)
            outputs = message["step_outputs"]
            if "build_matrix" in outputs and "build_matrix" not in previous.get("step_outputs", {}):
                self._matrix_table(outputs)
        if not self._pilot_pause.is_set():
            active = message["current_step"]
            label = STEP_LABELS.get(active, "Saving progress")
            sources, questions = len(message["plan"]["source_hashes"]), len(message["open_questions"])
            self.a_status.setText(f"{label}   ·   {sources} source{'s' if sources != 1 else ''}"
                                  f"   ·   {questions} open question{'s' if questions != 1 else ''}")
        self.a_usage.setText(_amounts(message))

    def _run_agent(self):
        base, runner = self._base, self._agent_runner
        if not base or not runner or self.tasks.worker is not None or self.external_busy:
            return
        try:
            if runner.state["plan"]["recipient"] and self._recipient() != "openrouter":
                raise PermissionError("Select OpenRouter to resume this AI pilot.")
            approval = pilot.preview(base, runner)
            if approval.model and not confirm_session(self, approval):
                self.a_status.setText("Cancelled. Nothing was sent.")
                return
            if runner is not self._agent_runner or base != self._base or self.tasks.worker is not None or self.external_busy:
                return
            if approval.model and self._recipient() != "openrouter":
                raise PermissionError("The selected provider changed. Review your settings.")
            self._pilot_pause = pause = Event()
            self._pilot_running = True
            self.btn_a_pause.setEnabled(True)
            self.a_status.setText("Checking source versions…")
            report = self.tasks.progress.emit
            digest = approval.fingerprint

            def work(stop):
                return RunCoordinator().run_pilot(
                    base, runner, approval, approved_fingerprint=digest, on_observe=report,
                    should_stop=stop, should_pause=pause.is_set)

            def done(state):
                self._pilot_running = False
                self._show_agent(state)

            def fail(reason):
                self._pilot_running = False
                self._open_after_error(base, approval.plan_id)
                self.a_status.setText(f"Pilot stopped · {reason}")

            self.tasks.start(work, done, fail)
        except ERRORS as exc:
            self._pilot_running = False
            self.a_status.setText(f"Cannot start · {exc}")
            self._sync_agent_buttons()

    def _open_after_error(self, base, plan_id):
        try:
            self._agent_runner = pilot.reopen(base, plan_id)
            self._show_agent(self._agent_runner.state)
        except ERRORS:
            self._clear_plan()

    def _resolve_request(self):
        if not self._agent_runner or not self._pilot_view.get("ambiguous_step"):
            return
        state = self._pilot_view
        step = STEP_LABELS.get(state["ambiguous_step"], "Previous request")
        choice = QMessageBox.question(
            self, "Resolve an unconfirmed request",
            f"{step} · {state['pending_dispatch'][:12]}\n"
            "Only continue if you have checked that the last request did not complete. "
            "A repeat uses the original limits and retains the earlier reservation. "
            "If unsure, leave the pilot paused.\n\nMark this request as incomplete?",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if choice != QMessageBox.Yes:
            return
        try:
            self._show_agent(self._agent_runner.resolve_ambiguous_step(
                already_completed=False, reviewer=self.a_reviewer.text().strip()))
        except ERRORS as exc:
            self.a_status.setText(str(exc))

    def _review_agent(self):
        from .research_studio_ui import _format_paths
        try:
            relative, paths, _ = pilot.review_files(self._base, self._agent_runner)
            self.rev_ms_path.setText(relative)
            self.rev_sources_path.setText(_format_paths(paths))
            self.rev_filter.setCurrentIndex(0)
            self.rev_version.setCurrentIndex(0)
            self.tabs.setCurrentIndex(0)
            self._run_local_review()
        except ERRORS as exc:
            self.a_status.setText(f"Cannot open the draft · {exc}")

    def _propose_agent(self):
        try:
            if self.pilot_project:
                target = pilot.project_target(self._base, self._agent_plan)
                pilot.review_files(self._base, self._agent_runner)
                if not self.prepare_project_draft:
                    raise ValueError("Open the original project in Research plan first.")
                self.prepare_project_draft(target)
            if not self._draft_store or not self._draft_store.current_version:
                raise ValueError("Open the destination manuscript in Writing first.")
            self._check_origin()
            if self.w_proposed_text.toPlainText() or self._active_proposal:
                raise ValueError("Finish the open edit in Writing before proposing a section.")
            target = self.w_ms_path.text().strip()
            current = self._draft_store.current_version
            existing = ()
            if self._review_report and self._review_report["manuscript_path"] == target:
                review_inputs = self._validated_inputs()
                if review_inputs and review_inputs[0] == current["content"]:
                    existing = review_inputs[1]
            proposal = pilot.propose_section(self._base, self._agent_runner, self._draft_store, target, existing)
            self.compare_transfer(proposal)
            if self.btn_w_accept.isEnabled():
                self.w_status.setText(f"Proposed for {target} · {current['version_id']}. Review citations before accepting.")
        except ERRORS as exc:
            self.tabs.setCurrentIndex(3)
            self.a_status.setText(f"Cannot propose · {exc}")
