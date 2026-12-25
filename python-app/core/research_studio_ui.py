"""R2-R5: Unified Qt Research Studio panel (Reviewer, Writing Assistant, Selective Rerun, Bounded Agent).

Wires the pure-Python R2-R5 engines directly into Labs without adding external network calls:
- Tab 1 (R2): Review existing Markdown/text manuscript + local sources, Evidence Inspector,
  attributable human decisions (Confirm / Request revision / Dismiss with reason) and report export.
- Tab 2 (R3): Versioned draft history, scoped revision proposals, scientific risk comparison,
  Accept (with table lock), Reject, and append-only Undo.
- Tab 3 (R4): Change impact analyzer and read-only selective rerun dry-run preview.
- Tab 4 (R5): Bounded autonomous agent pilot Plan -> Approve -> Observe -> Pause/Stop.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import bounded_agent as AGENT
from . import manuscript_reviewer as REVIEWER
from . import selective_rerun as RERUN
from . import writing_assistant as WRITER
from .research_project import sha, unlinked


class ResearchStudioPanel(QWidget):
    """Integrated R2-R5 desktop studio under Labs -> More -> Review & Assistant."""

    def __init__(self, *, recipient_fn=None, parent=None):
        super().__init__(parent)
        self._base: Path | None = None
        self._recipient_fn = recipient_fn

        # R2 state
        self._review_report: dict | None = None
        self._review_ms_sha: str = ""
        # R3 state
        self._draft_store: WRITER.DraftVersionStore | None = None
        self._active_proposal: WRITER.RevisionProposal | None = None
        # R5 state
        self._agent_plan: dict | None = None
        self._agent_runner: AGENT.BoundedAgentRunner | None = None
        self._agent_stop_flag: dict = {"stop": False}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self.lbl_ws = QLabel("Research Studio (R2–R5) · No workspace selected")
        self.lbl_ws.setObjectName("crewhead")
        self.lbl_ws.setTextFormat(Qt.PlainText)
        root.addWidget(self.lbl_ws)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_review_tab(), "Reviewer (R2)")
        self.tabs.addTab(self._build_writing_tab(), "Writing Assistant (R3)")
        self.tabs.addTab(self._build_rerun_tab(), "Selective Rerun (R4)")
        self.tabs.addTab(self._build_agent_tab(), "Bounded Agent (R5)")
        root.addWidget(self.tabs, 1)

    @property
    def base(self) -> Path | None:
        return self._base

    def _recipient(self) -> str:
        if callable(self._recipient_fn):
            try:
                return str(self._recipient_fn() or "")
            except Exception:  # noqa: BLE001
                return ""
        return "openrouter"

    def set_workspace(self, base: str | Path | None) -> None:
        new_base = Path(base).expanduser().resolve() if base else None
        if new_base != self._base:
            self._base = new_base
            self._reset_state()
        self.lbl_ws.setText(
            f"Research Studio (R2–R5) · {self._base.name}" if self._base else "Research Studio (R2–R5) · No workspace"
        )
        self._refresh_rerun_runs()

    def _reset_state(self) -> None:
        self._review_report = None
        self._review_ms_sha = ""
        self.rev_findings.clear()
        self.rev_inspector.clear()
        self.rev_status.setText("")

        self._draft_store = None
        self._active_proposal = None
        self.w_versions.clear()
        self.w_diff.clear()
        self.w_status.setText("")

        self.r_preview_out.clear()
        self._agent_plan = None
        self._agent_runner = None
        self._agent_stop_flag = {"stop": False}
        self.a_plan_out.clear()
        self.a_status.setText("No plan created.")

    # ========================= R2: Reviewer Tab =========================
    def _build_review_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(6)

        form = QFormLayout()
        self.rev_ms_path = QLineEdit("draft.md")
        self.rev_ms_path.setPlaceholderText("Workspace-relative Markdown or text file, e.g. draft.md")
        form.addRow("Manuscript path:", self.rev_ms_path)

        self.rev_sources_path = QLineEdit("")
        self.rev_sources_path.setPlaceholderText("Comma-separated local sources, e.g. source1.csv, notes.md")
        form.addRow("Local sources:", self.rev_sources_path)
        v.addLayout(form)

        bar = QHBoxLayout()
        self.btn_check_locally = QPushButton("Check locally (0 AI calls)")
        self.btn_check_locally.setObjectName("primary")
        self.btn_check_locally.clicked.connect(self._run_local_review)
        bar.addWidget(self.btn_check_locally)

        self.rev_filter = QComboBox()
        self.rev_filter.addItems(["all", *REVIEWER.CLAIM_STATUSES])
        self.rev_filter.currentTextChanged.connect(self._render_review_findings)
        bar.addWidget(QLabel("Filter:"))
        bar.addWidget(self.rev_filter)

        self.btn_export_review_md = QPushButton("Export Markdown")
        self.btn_export_review_md.clicked.connect(lambda: self._export_review("markdown"))
        bar.addWidget(self.btn_export_review_md)
        self.btn_export_review_json = QPushButton("Export JSON")
        self.btn_export_review_json.clicked.connect(lambda: self._export_review("json"))
        bar.addWidget(self.btn_export_review_json)
        bar.addStretch(1)
        v.addLayout(bar)

        self.rev_status = QLabel("")
        self.rev_status.setObjectName("hint")
        self.rev_status.setWordWrap(True)
        self.rev_status.setTextFormat(Qt.PlainText)
        v.addWidget(self.rev_status)

        split = QSplitter(Qt.Horizontal)
        self.rev_findings = QListWidget()
        self.rev_findings.currentItemChanged.connect(self._show_finding_detail)
        split.addWidget(self.rev_findings)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(QLabel("Evidence Inspector & Human Decision"))
        self.rev_inspector = QPlainTextEdit()
        self.rev_inspector.setReadOnly(True)
        rv.addWidget(self.rev_inspector, 1)

        dec_row = QHBoxLayout()
        self.rev_reviewer_name = QLineEdit("researcher")
        self.rev_reviewer_name.setPlaceholderText("Reviewer name")
        self.rev_decision_reason = QLineEdit("")
        self.rev_decision_reason.setPlaceholderText("Reason (required for Dismiss)")
        dec_row.addWidget(self.rev_reviewer_name, 1)
        dec_row.addWidget(self.rev_decision_reason, 2)
        rv.addLayout(dec_row)

        btns = QHBoxLayout()
        self.btn_rev_confirm = QPushButton("Confirm issue")
        self.btn_rev_confirm.clicked.connect(lambda: self._record_review_decision("confirm"))
        self.btn_rev_request = QPushButton("Request revision")
        self.btn_rev_request.clicked.connect(lambda: self._record_review_decision("request_revision"))
        self.btn_rev_dismiss = QPushButton("Dismiss")
        self.btn_rev_dismiss.clicked.connect(lambda: self._record_review_decision("dismiss"))
        btns.addWidget(self.btn_rev_confirm)
        btns.addWidget(self.btn_rev_request)
        btns.addWidget(self.btn_rev_dismiss)
        btns.addStretch(1)
        rv.addLayout(btns)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        v.addWidget(split, 1)
        return w

    def _run_local_review(self) -> None:
        if self._base is None:
            self.rev_status.setText("Select a workspace first.")
            return
        ms_rel = self.rev_ms_path.text().strip()
        src_rels = [s.strip() for s in self.rev_sources_path.text().split(",") if s.strip()]
        try:
            text, ms_sha, sources = REVIEWER.load_manuscript_and_sources(self._base, ms_rel, src_rels)
            report = REVIEWER.check_locally(text, sources)
        except Exception as exc:  # noqa: BLE001
            self.rev_status.setText(f"Local check failed: {exc}")
            return
        self._review_report = report
        self._review_ms_sha = ms_sha
        summary = report["summary"]
        lim = " · " + "; ".join(report["limitations"]) if report["limitations"] else ""
        self.rev_status.setText(
            f"Checked {summary['total_claims']} claim(s) · {summary['issues_count']} high/medium issue(s) · "
            f"SHA {ms_sha[:12]}{lim}"
        )
        self._render_review_findings()

    def _render_review_findings(self) -> None:
        self.rev_findings.clear()
        if not self._review_report:
            self.rev_inspector.clear()
            return
        wanted = self.rev_filter.currentText()
        for f in self._review_report.get("findings") or []:
            if wanted != "all" and f.get("status") != wanted:
                continue
            item = QListWidgetItem(
                f"{f['finding_id']} [{f['severity'].upper()}] {f['status']} · L{f['line']} · {f['claim'][:70]}"
            )
            item.setData(Qt.UserRole, f)
            self.rev_findings.addItem(item)
        if self.rev_findings.count() > 0:
            self.rev_findings.setCurrentRow(0)
        else:
            self.rev_inspector.setPlainText("No findings match the current filter.")

    def _show_finding_detail(self, current, _previous) -> None:
        if current is None:
            self.rev_inspector.clear()
            return
        f = current.data(Qt.UserRole)
        if not isinstance(f, dict):
            return
        lines = [
            f"Finding: {f['finding_id']} ({f['category']})",
            f"Status: {f['status']} · Severity: {f['severity']} · Line: {f['line']} · Span: [{f['start']}, {f['end']}]",
            f"Claim: {f['claim']}",
            f"Reason: {f['reason']}",
        ]
        if f.get("suggestion"):
            lines.append(f"Suggestion: {f['suggestion']}")
        quotes = f.get("source_quotes") or []
        if quotes:
            lines.append("")
            lines.append("Source Quotes:")
            for q in quotes:
                lines.append(
                    f"  - {q['source_id']} ({q['scope']}, {q['matched_value']} {q['matched_unit']} vs expected {q['expected_unit']}): {q['quote']}"
                )
        if self._base and self._review_ms_sha:
            decs = [
                d
                for d in REVIEWER.load_human_decisions(self._base, manuscript_sha256=self._review_ms_sha)
                if d.get("finding_id") == f["finding_id"]
            ]
            if decs:
                lines.append("")
                lines.append("Human Decisions:")
                for d in decs:
                    lines.append(f"  - {d['decision']} by {d['reviewer']} ({d['decided_at']}): {d.get('reason', '')}")
        self.rev_inspector.setPlainText("\n".join(lines))

    def _record_review_decision(self, decision: str) -> None:
        item = self.rev_findings.currentItem()
        if item is None or self._base is None or not self._review_ms_sha:
            self.rev_status.setText("Run Check locally and select a finding first.")
            return
        f = item.data(Qt.UserRole)
        try:
            REVIEWER.record_human_decision(
                self._base,
                manuscript_sha256=self._review_ms_sha,
                finding_id=f["finding_id"],
                decision=decision,
                reviewer=self.rev_reviewer_name.text().strip(),
                reason=self.rev_decision_reason.text().strip(),
            )
        except Exception as exc:  # noqa: BLE001
            self.rev_status.setText(f"Could not save decision: {exc}")
            return
        self.rev_status.setText(f"Saved human decision '{decision}' for {f['finding_id']}.")
        self._show_finding_detail(item, None)

    def _export_review(self, fmt: str) -> None:
        if self._base is None or not self._review_report:
            self.rev_status.setText("Run Check locally before exporting.")
            return
        decs = REVIEWER.load_human_decisions(self._base, manuscript_sha256=self._review_ms_sha)
        content = REVIEWER.export_review_report(self._review_report, decs, fmt=fmt)
        out_name = "review_report.md" if fmt == "markdown" else "review_report.json"
        target = unlinked(self._base, out_name)
        target.write_text(content, encoding="utf-8")
        self.rev_status.setText(f"Exported {out_name} ({len(content)} chars) locally.")

    # ========================= R3: Writing Assistant Tab =========================
    def _build_writing_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(6)

        top = QHBoxLayout()
        self.w_ms_path = QLineEdit("draft.md")
        self.btn_w_load = QPushButton("Load into version history")
        self.btn_w_load.clicked.connect(self._load_writing_store)
        self.btn_w_undo = QPushButton("Undo")
        self.btn_w_undo.clicked.connect(self._undo_writing_version)
        top.addWidget(QLabel("Draft:"))
        top.addWidget(self.w_ms_path, 1)
        top.addWidget(self.btn_w_load)
        top.addWidget(self.btn_w_undo)
        v.addLayout(top)

        self.w_status = QLabel("")
        self.w_status.setObjectName("hint")
        self.w_status.setWordWrap(True)
        self.w_status.setTextFormat(Qt.PlainText)
        v.addWidget(self.w_status)

        form = QFormLayout()
        self.w_target_text = QLineEdit("")
        self.w_target_text.setPlaceholderText("Exact sentence/excerpt to revise")
        form.addRow("Target excerpt:", self.w_target_text)
        self.w_proposed_text = QLineEdit("")
        self.w_proposed_text.setPlaceholderText("Proposed replacement text")
        form.addRow("Proposed text:", self.w_proposed_text)
        self.w_reason = QLineEdit("")
        self.w_reason.setPlaceholderText("Revision reason")
        form.addRow("Reason:", self.w_reason)
        v.addLayout(form)

        btns = QHBoxLayout()
        self.btn_w_compare = QPushButton("Compare proposal")
        self.btn_w_compare.clicked.connect(self._compare_writing_proposal)
        self.btn_w_accept = QPushButton("Accept (new version)")
        self.btn_w_accept.setObjectName("primary")
        self.btn_w_accept.clicked.connect(self._accept_writing_proposal)
        self.btn_w_reject = QPushButton("Reject")
        self.btn_w_reject.clicked.connect(self._reject_writing_proposal)
        btns.addWidget(self.btn_w_compare)
        btns.addWidget(self.btn_w_accept)
        btns.addWidget(self.btn_w_reject)
        btns.addStretch(1)
        v.addLayout(btns)

        split = QSplitter(Qt.Horizontal)
        self.w_versions = QListWidget()
        split.addWidget(self.w_versions)
        self.w_diff = QPlainTextEdit()
        self.w_diff.setReadOnly(True)
        split.addWidget(self.w_diff)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        v.addWidget(split, 1)
        return w

    def _load_writing_store(self) -> None:
        if self._base is None:
            self.w_status.setText("Select a workspace first.")
            return
        try:
            path = unlinked(self._base, self.w_ms_path.text().strip())
            text = path.read_text(encoding="utf-8-sig")
            store = WRITER.DraftVersionStore(self._base)
            store.initialize(text, origin="initial", note=f"Loaded from {path.name}")
            self._draft_store = store
            self._active_proposal = None
            self._render_writing_versions()
            cur = store.current_version
            self.w_status.setText(f"Active version: {cur['version_id']} · SHA {cur['sha256'][:12]} · reviewed_draft={cur['reviewed_draft']}")
        except Exception as exc:  # noqa: BLE001
            self.w_status.setText(f"Could not load draft: {exc}")

    def _render_writing_versions(self) -> None:
        self.w_versions.clear()
        if not self._draft_store:
            return
        cur_id = (self._draft_store.current_version or {}).get("version_id")
        for ver in reversed(self._draft_store.versions):
            marker = "* " if ver["version_id"] == cur_id else "  "
            self.w_versions.addItem(
                f"{marker}{ver['version_id']} ({ver['origin']}) · {ver['sha256'][:10]} · {ver.get('note', '')}"
            )

    def _compare_writing_proposal(self) -> None:
        if self._draft_store is None or self._draft_store.current_version is None:
            self.w_status.setText("Load a draft into version history first.")
            return
        content = self._draft_store.current_version["content"]
        target = self.w_target_text.text()
        if not target or target not in content:
            self.w_status.setText("Target excerpt not found verbatim in the current version.")
            return
        start = content.index(target)
        end = start + len(target)
        try:
            prop = self._draft_store.create_proposal(
                start=start,
                end=end,
                proposed_excerpt=self.w_proposed_text.text(),
                reason=self.w_reason.text().strip() or "Scoped revision",
            )
            diff = self._draft_store.compare_proposal(prop)
        except Exception as exc:  # noqa: BLE001
            self.w_status.setText(f"Proposal error: {exc}")
            return
        self._active_proposal = prop
        flags = [
            f"numbers_changed={diff['numbers_changed']}",
            f"units_changed={diff['units_changed']}",
            f"citations_changed={diff['citations_changed']}",
            f"tables_changed={diff['tables_changed']}",
            f"formulas_changed={diff['formulas_changed']}",
            f"claim_strength_increased={diff['claim_strength_increased']}",
        ]
        self.w_diff.setPlainText("Risk flags: " + ", ".join(flags) + "\n\n" + diff["unified_diff"])
        self.w_status.setText(f"Prepared proposal {prop.proposal_id} on {prop.base_version_id}.")

    def _accept_writing_proposal(self) -> None:
        if self._draft_store is None or self._active_proposal is None:
            self.w_status.setText("Compare a proposal first.")
            return
        try:
            ver = self._draft_store.accept_proposal(self._active_proposal, lock_tables=True)
        except Exception as exc:  # noqa: BLE001
            self.w_status.setText(f"Accept blocked: {exc}")
            return
        self._active_proposal = None
        self._render_writing_versions()
        self.w_status.setText(f"Accepted -> {ver['version_id']} (reviewed_draft=False; recheck required).")

    def _reject_writing_proposal(self) -> None:
        if self._draft_store is None or self._active_proposal is None:
            self.w_status.setText("No active proposal to reject.")
            return
        self._draft_store.reject_proposal(self._active_proposal, reason=self.w_reason.text().strip())
        self._active_proposal = None
        self.w_status.setText("Proposal rejected; current draft version unchanged.")

    def _undo_writing_version(self) -> None:
        if self._draft_store is None:
            self.w_status.setText("Load a draft first.")
            return
        try:
            ver = self._draft_store.undo()
        except Exception as exc:  # noqa: BLE001
            self.w_status.setText(f"Undo failed: {exc}")
            return
        self._active_proposal = None
        self._render_writing_versions()
        self.w_status.setText(f"Undone -> {ver['version_id']} (restored {ver.get('restored_from_version_id', '')}).")

    # ========================= R4: Selective Rerun Tab =========================
    def _build_rerun_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(6)

        form = QFormLayout()
        self.r_change_kind = QComboBox()
        self.r_change_kind.addItems(list(RERUN.CHANGE_KINDS))
        self.r_change_kind.currentTextChanged.connect(self._update_change_impact)
        form.addRow("Change kind:", self.r_change_kind)

        self.r_run_combo = QComboBox()
        form.addRow("Saved run:", self.r_run_combo)

        self.r_node_combo = QComboBox()
        self.r_node_combo.addItems(list(RERUN.SUPPORTED_RERUN_NODES))
        form.addRow("Retry entry node:", self.r_node_combo)
        v.addLayout(form)

        self.lbl_r_impact = QLabel("")
        self.lbl_r_impact.setObjectName("hint")
        self.lbl_r_impact.setWordWrap(True)
        self.lbl_r_impact.setTextFormat(Qt.PlainText)
        v.addWidget(self.lbl_r_impact)

        bar = QHBoxLayout()
        self.btn_r_preview = QPushButton("Preview selective rerun (read-only)")
        self.btn_r_preview.setObjectName("primary")
        self.btn_r_preview.clicked.connect(self._run_rerun_preview)
        bar.addWidget(self.btn_r_preview)
        bar.addStretch(1)
        v.addLayout(bar)

        self.r_preview_out = QPlainTextEdit()
        self.r_preview_out.setReadOnly(True)
        v.addWidget(self.r_preview_out, 1)
        self._update_change_impact(self.r_change_kind.currentText())
        return w

    def _refresh_rerun_runs(self) -> None:
        self.r_run_combo.clear()
        if self._base is None:
            return
        runs_root = self._base / "runs"
        if not runs_root.is_dir():
            return
        for entry in sorted(runs_root.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and (entry / "context" / "checkpoint.json").is_file():
                self.r_run_combo.addItem(entry.name, str(entry.resolve()))

    def _update_change_impact(self, kind: str) -> None:
        impact = RERUN.analyze_change_impact(kind)
        rec = impact.recommended_node or "stop / re-consent"
        notice = f" Note: {impact.uncertainty_notice}" if impact.uncertainty_notice else ""
        self.lbl_r_impact.setText(
            f"Retained: {', '.join(impact.retained) or 'none'} · "
            f"Recheck: {', '.join(impact.recheck)} · "
            f"Recommended entry: {rec} · Re-consent: {impact.requires_reconsent}{notice}"
        )

    def _run_rerun_preview(self) -> None:
        run_dir = self.r_run_combo.currentData()
        if not run_dir:
            self.r_preview_out.setPlainText("No saved run with a checkpoint found in this workspace.")
            return
        node = self.r_node_combo.currentText()
        plan = RERUN.preview_selective_rerun(
            run_dir,
            node,
            workspace_base=self._base,
            recipient=self._recipient(),
        )
        lines = [
            f"Can rerun: {plan['can_rerun']} (entry node: {plan['node_name']})",
            f"Retained nodes: {', '.join(plan['retained_nodes']) or 'none'}",
            f"Rerun nodes: {', '.join(plan['rerun_nodes']) or 'none'}",
            f"Budget: {plan['budget']}",
        ]
        if plan["blockers"]:
            lines.append("Blockers:")
            for b in plan["blockers"]:
                lines.append(f"  - {b}")
        self.r_preview_out.setPlainText("\n".join(lines))

    # ========================= R5: Bounded Agent Tab =========================
    def _build_agent_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(6)

        form = QFormLayout()
        self.a_goal = QLineEdit("Synthesize approved sources into a Related Work draft")
        form.addRow("Pilot goal:", self.a_goal)
        self.a_sources = QLineEdit("")
        self.a_sources.setPlaceholderText("Comma-separated approved source paths (max 10; no web search)")
        form.addRow("Approved sources:", self.a_sources)

        caps = QHBoxLayout()
        self.a_max_req = QSpinBox()
        self.a_max_req.setRange(1, 20)
        self.a_max_req.setValue(20)
        self.a_max_tok = QSpinBox()
        self.a_max_tok.setRange(1000, 1000000)
        self.a_max_tok.setSingleStep(10000)
        self.a_max_tok.setValue(100000)
        self.a_max_sec = QSpinBox()
        self.a_max_sec.setRange(60, 1800)
        self.a_max_sec.setValue(1800)
        caps.addWidget(QLabel("Max req:"))
        caps.addWidget(self.a_max_req)
        caps.addWidget(QLabel("Max tokens:"))
        caps.addWidget(self.a_max_tok)
        caps.addWidget(QLabel("Max sec:"))
        caps.addWidget(self.a_max_sec)
        form.addRow("Pilot limits:", caps)

        self.a_reviewer = QLineEdit("researcher")
        form.addRow("Approver:", self.a_reviewer)
        v.addLayout(form)

        bar = QHBoxLayout()
        self.btn_a_plan = QPushButton("Build pilot plan")
        self.btn_a_plan.clicked.connect(self._build_agent_plan)
        self.btn_a_approve = QPushButton("Approve plan")
        self.btn_a_approve.setObjectName("primary")
        self.btn_a_approve.clicked.connect(self._approve_agent_plan)
        self.btn_a_stop = QPushButton("Pause / Stop")
        self.btn_a_stop.clicked.connect(self._stop_agent)
        bar.addWidget(self.btn_a_plan)
        bar.addWidget(self.btn_a_approve)
        bar.addWidget(self.btn_a_stop)
        bar.addStretch(1)
        v.addLayout(bar)

        self.a_status = QLabel("No plan created.")
        self.a_status.setObjectName("hint")
        self.a_status.setWordWrap(True)
        self.a_status.setTextFormat(Qt.PlainText)
        v.addWidget(self.a_status)

        self.a_plan_out = QPlainTextEdit()
        self.a_plan_out.setReadOnly(True)
        v.addWidget(self.a_plan_out, 1)
        return w

    def _build_agent_plan(self) -> None:
        if self._base is None:
            self.a_status.setText("Select a workspace first.")
            return
        rels = [s.strip() for s in self.a_sources.text().split(",") if s.strip()]
        if not rels:
            self.a_status.setText("Provide at least 1 approved source file inside the workspace.")
            return
        try:
            hashes = {}
            for idx, rel in enumerate(rels, start=1):
                path = unlinked(self._base, rel)
                if not path.is_file():
                    raise FileNotFoundError(f"Source file not found: {rel}")
                hashes[f"S{idx}:{rel}"] = sha(path.read_bytes())
            limits = AGENT.AgentLimits(
                max_sources=min(10, len(hashes)),
                max_requests=self.a_max_req.value(),
                max_tokens=self.a_max_tok.value(),
                max_seconds=self.a_max_sec.value(),
            )
            plan = AGENT.build_pilot_plan(self.a_goal.text().strip(), hashes, limits=limits)
            self._agent_stop_flag = {"stop": False}
            self._agent_plan = plan
            self._agent_runner = AGENT.BoundedAgentRunner(
                self._base / "agent_pilot",
                plan,
                stop_flag=self._agent_stop_flag,
            )
        except Exception as exc:  # noqa: BLE001
            self.a_status.setText(f"Could not build plan: {exc}")
            return
        lines = [
            f"Plan ID: {plan['plan_id']} · SHA: {plan['plan_sha256'][:12]}",
            f"Mode: {plan['mode']} · Outside web search: {plan['outside_web_search']}",
            f"Limits: {plan['limits']}",
            "Steps:",
            *[f"  {i}. {s['step_id']} [{s['tool']}] -> {s['outputs']} (stop: {', '.join(s['stop_conditions'])})"
              for i, s in enumerate(plan["steps"], start=1)],
        ]
        self.a_plan_out.setPlainText("\n".join(lines))
        self.a_status.setText("Plan built. Status: awaiting_plan_approval.")

    def _approve_agent_plan(self) -> None:
        if self._agent_runner is None:
            self.a_status.setText("Build a pilot plan first.")
            return
        try:
            st = self._agent_runner.approve_plan(reviewer=self.a_reviewer.text().strip())
        except Exception as exc:  # noqa: BLE001
            self.a_status.setText(f"Approval failed: {exc}")
            return
        self.a_status.setText(f"Plan approved by {self.a_reviewer.text().strip()} · Status: {st['status']}.")

    def _stop_agent(self) -> None:
        self._agent_stop_flag["stop"] = True
        self.a_status.setText("Stop requested for bounded agent pilot.")
