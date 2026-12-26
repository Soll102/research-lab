"""R2-R5: Unified Qt Research Studio panel (Reviewer, Writing Assistant, Selective Rerun, Bounded Agent).

Local actions remain offline. Only explicitly approved requests can reach Studio model tools.
- Tab 1 (R2): Review existing Markdown/text manuscript + local sources, Evidence Inspector,
  attributable human decisions (Confirm / Request revision / Dismiss with reason) and report export.
- Tab 2 (R3): Versioned draft history, scoped revision proposals, scientific risk comparison,
  Accept (with table lock), Reject, and append-only Undo.
- Tab 3 (R4): Confirm a pinned writer or reviewer retry after a local scope preview.
- Tab 4 (R5): Bounded Related Work synthesis, recovery and review of separate drafts.
"""
from __future__ import annotations

import csv
import json
import re
import tempfile
from io import StringIO
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCursor, QTextCharFormat, QTextFormat
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QMessageBox,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTabBar,
    QTextBrowser,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import bounded_agent as AGENT
from .agent_pilot_ui import PilotUi
from . import manuscript_reviewer as REVIEWER
from . import project_results, project_signoff
from . import review_checks as CHECKS
from . import passage_assistance as ASSIST
from .studio_tasks_ui import StudioTasks
from . import selective_rerun as RERUN
from . import writing_assistant as WRITER
from . import version_exports as EXPORTS
from . import workspace as WS
from .research_project import read_bytes, read_record, sha, unlinked
from .ui_design import FONT_TITLE, SLATE, configure_labs_tool_scroll


def _paths(value):
    return [p.strip() for p in next(csv.reader([value], skipinitialspace=True, strict=True)) if p.strip()]


def _format_paths(paths):
    buf = StringIO()
    csv.writer(buf, lineterminator="").writerow(paths)
    return buf.getvalue()


def _save_copy(base, relative, data, *, reuse=False):
    """Keep imported files and previous exports intact."""
    path = Path(relative)
    with WS.metadata_update(base):
        for n in range(1, 1001):
            name = relative if n == 1 else path.with_name(f"{path.stem}-{n}{path.suffix}").as_posix()
            target = unlinked(base, name)
            if not target.exists():
                WS.atomic_write(target, data, base=base)
                return name
            if reuse:
                if read_record(target) == data:
                    return name
                raise ValueError("The local copy changed. Choose a different name.")
    raise ValueError("Too many copies. Move earlier exports first.")


class _DiffColors(QSyntaxHighlighter):
    def highlightBlock(self, text):
        if text.startswith(("+ ", "− ")):
            from PySide6.QtGui import QTextCharFormat
            fmt = QTextCharFormat()
            if text.startswith("+"):
                fmt.setForeground(QColor("#11654F"))
                fmt.setBackground(QColor(74, 134, 99, 38))
            else:
                fmt.setForeground(QColor("#A72A43"))
                fmt.setBackground(QColor(154, 98, 98, 36))
            self.setFormat(0, len(text), fmt)


def _reader(name):
    reader = QPlainTextEdit()
    reader.setObjectName("passage")
    reader.setReadOnly(True)
    reader.setMinimumHeight(100)
    reader.setAccessibleName(name)
    return reader


def _hint():
    label = QLabel()
    label.setObjectName("hint")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def _heading(title):
    label = QLabel(title)
    label.setObjectName("sectionhead")
    return label


def _column(split):
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    split.setHandleWidth(14)
    split.addWidget(body)
    return body, layout


class DraftPreview(QTextBrowser):
    """Format only section headings. No HTML, images or external links are loaded."""

    def __init__(self):
        super().__init__()
        self.setObjectName("draftPreview")
        self.setAccessibleName("Draft preview. Select text to edit.")
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setMinimumHeight(155)

    def display(self, text):
        # Keep one block per original line. The block number and length delta
        # identify the raw Markdown offset even for repeated text after emoji.
        if len(text) > 180_000 or text.count("\n") > 4000:
            self.clear()
            return False
        lines = text.split("\n")
        headings = {}
        fenced = False
        for i, line in enumerate(lines):
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
            match = re.match(r"^(#{1,6})[ \t]+", line)
            if match and not fenced:
                headings[i] = len(match[1])
                lines[i] = line[match.end():]
        self.setPlainText("\n".join(lines))
        doc = self.document()
        doc.setDocumentMargin(20)
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        for index, level in headings.items():
            block = doc.findBlockByNumber(index)
            if not block.isValid():
                continue
            cursor.setPosition(block.position())
            cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            style = QTextCharFormat()
            style.setFontFamilies([FONT_TITLE])
            style.setFontWeight(375 if level == 1 else 440)
            style.setProperty(QTextFormat.FontPixelSize, 27 if level == 1 else 19)
            style.setForeground(QColor(SLATE["strong"]))
            cursor.mergeCharFormat(style)
        cursor.endEditBlock()
        self.verticalScrollBar().setValue(0)
        return True

    def selection_in(self, source):
        selection = self.textCursor()
        if not selection.hasSelection():
            return None
        result = source.textCursor()
        for pos, mode in ((selection.selectionStart(), QTextCursor.MoveAnchor),
                          (selection.selectionEnd(), QTextCursor.KeepAnchor)):
            shown = self.document().findBlock(pos)
            raw = source.document().findBlockByNumber(shown.blockNumber())
            if not raw.isValid() or raw.length() < shown.length():
                return None
            result.setPosition(raw.position() + raw.length() - shown.length() + pos - shown.position(), mode)
        if result.selectedText() != selection.selectedText():
            return None
        return result


class ResearchStudioPanel(PilotUi, QWidget):
    """Desktop tools for manuscript review, revision and planning."""

    rerunRequested = Signal(object)
    pilotContextChanged = Signal()

    def __init__(self, *, recipient_fn=None, render_pdf=None, parent=None):
        super().__init__(parent)
        self._base: Path | None = None
        self._recipient_fn = recipient_fn
        self._render_pdf = render_pdf
        self.tasks = StudioTasks(self)
        self.external_busy = False

        # R2 state
        self._review_report: dict | None = None
        self._review_ms_sha: str = ""
        self._library_hashes = {}
        # R3 state
        self._draft_store: WRITER.DraftVersionStore | None = None
        self._active_proposal: WRITER.RevisionProposal | None = None
        # R5 state
        self._agent_plan: dict | None = None
        self._agent_runner: AGENT.BoundedAgentRunner | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self.setObjectName("studio")
        self.lbl_ws = _hint()
        self.lbl_ws.setWordWrap(False)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        for title, build in (("Reviewer", self._build_review_tab), ("Writing", self._build_writing_tab),
                             ("Selective rerun", self._build_rerun_tab)):
            scroll = QScrollArea()
            configure_labs_tool_scroll(scroll, build(), title)
            self.tabs.addTab(scroll, title)
        self.tabs.addTab(self._build_agent_tab(), "Agent pilot")
        self.tabs.currentChanged.connect(self._studio_tab_changed)
        corner = QWidget()
        controls = QHBoxLayout(corner)
        controls.setContentsMargins(0, 0, 0, 0)
        self.btn_stop_task = QPushButton("Stop")
        self.btn_stop_task.clicked.connect(self.tasks.cancel)
        self.btn_stop_task.hide()
        controls.addWidget(self.lbl_ws)
        controls.addWidget(self.btn_stop_task)
        self.tabs.setCornerWidget(corner)
        self.tasks.busyChanged.connect(self._task_busy)
        root.addWidget(self.tabs, 1)
        self._clear_plan()

    def _task_busy(self, running):
        self.btn_stop_task.setVisible(running and not self._pilot_running)
        self.lbl_ws.setVisible(not running)
        self._sync_review_actions()
        if hasattr(self, "btn_w_suggest"):
            self.btn_w_suggest.setEnabled(bool(self._span and not running))
        if hasattr(self, "btn_r_start"):
            self.btn_r_start.setEnabled(not running and self._retry_plan is not None)
        if hasattr(self, "_sync_agent_buttons"):
            self._sync_agent_buttons()

    def set_external_busy(self, busy):
        self.external_busy = bool(busy)
        self.setEnabled(not busy or self.tasks.worker is not None)
        self._sync_agent_buttons()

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

    def _studio_tab_changed(self, index):
        if index == 2:
            self._refresh_rerun_runs()
        else:
            self._invalidate_rerun()
        self._sync_pilot_return()

    def _sync_pilot_return(self):
        state = self._pilot_view or {}
        path = self.rev_ms_path.text().strip()
        self.btn_return_pilot.setVisible(bool(
            state.get("status") == "awaiting_review" and path ==
            f"agent_pilot/{state['plan']['plan_id']}/{state['draft_rel_path']}"))

    def set_workspace(self, base: str | Path | None) -> None:
        new_base = Path(base).expanduser().resolve() if base else None
        if new_base != self._base:
            self.tasks.invalidate()
            self._base = new_base
            self._reset_state()
        self.lbl_ws.setText(f"Workspace · {self._base.name[:22]}" if self._base else "No workspace")
        if self.tabs.currentIndex() == 2:
            self._refresh_rerun_runs()

    def _reset_state(self) -> None:
        self._library_hashes.clear()
        self.r_run_combo.clear()
        self.btn_r_preview.setEnabled(False)
        self._clear_review()
        self._clear_writing()
        self.rev_ms_path.setText("draft.md")
        self.rev_sources_path.clear()
        self.rev_filter.setCurrentIndex(0)
        self.rev_version.setCurrentIndex(0)
        self.rev_reviewer_name.setText("researcher")
        self.w_ms_path.setText("draft.md")
        self._invalidate_rerun()
        self.r_change_kind.setCurrentIndex(0)
        self._update_change_impact()
        self.pilot_project = None
        self.a_mode.setCurrentIndex(0)
        self.a_sources.clear()
        self.a_goal.setText("Synthesize approved sources into a Related Work draft")
        self.a_reviewer.setText("researcher")
        self._clear_plan()

    def _browse(self, field, *, sources=False):
        if not self._base:
            return
        if sources:
            files, _ = QFileDialog.getOpenFileNames(
                self, "Choose evidence in citation order", str(self._base),
                "Evidence (*.md *.markdown *.txt *.csv *.tsv *.json *.jsonl *.bib *.ris *.log *.pdf)")
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Choose a manuscript", str(self._base),
                "Manuscript (*.md *.markdown *.txt *.pdf)" if field is self.rev_ms_path
                else "Editable draft (*.md *.markdown *.txt)")
            files = [path] if path else []
        if not files:
            return
        try:
            paths = []
            external = []
            for file in files:
                path = Path(file)
                if path.is_relative_to(self._base):
                    rel = path.relative_to(self._base).as_posix()
                    unlinked(self._base, rel)
                else:
                    safe_path = unlinked(path.parent, path.name)
                    if path.suffix.lower() == ".pdf":
                        data = read_record(safe_path)
                        if not data.startswith(b"%PDF-"):
                            raise ValueError("The chosen file is not a PDF.")
                    else:
                        data = read_bytes(safe_path)
                        data.decode("utf-8-sig")
                    rel = f"notes/review/{sha(data)[:16]}-{path.name}"
                    external.append((rel, data))
                paths.append(rel)
            if external:
                answer = QMessageBox.question(
                    self, "Import local files",
                    f"Copy {len(external)} file(s) to notes/review in this workspace? "
                    "They will stay on disk. No files will be sent to a model.",
                    QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
                if answer != QMessageBox.Yes:
                    return
                for rel, data in external:
                    _save_copy(self._base, rel, data, reuse=True)
            field.setText(_format_paths(paths) if sources else paths[0])
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not open files", str(exc))

    def _file_row(self, layout, label, field, *, sources=False):
        row = QHBoxLayout()
        field.setAccessibleName(label)
        row.addWidget(field, 1)
        browse = QPushButton("Browse…")
        browse.setAccessibleName("Choose " + label.lower())
        browse.clicked.connect(lambda: self._browse(field, sources=sources))
        row.addWidget(browse)
        layout.addRow(label, row)
        return row

    def _build_review_tab(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(8)
        form = QFormLayout()
        self.rev_ms_path = QLineEdit("draft.md")
        row = self._file_row(form, "Manuscript", self.rev_ms_path)
        self.rev_version = QComboBox()
        self.rev_version.addItems(["Latest edit", "Original file"])
        self.rev_version.setAccessibleName("Manuscript version")
        row.addWidget(self.rev_version)
        self.rev_sources_path = QLineEdit()
        self.rev_sources_path.setPlaceholderText("Optional · Files in citation order, e.g. trial.csv, notes.md")
        self._file_row(form, "Evidence", self.rev_sources_path, sources=True)
        v.addLayout(form)
        bar = QHBoxLayout()
        self.btn_check_locally = QPushButton("Check locally")
        self.btn_check_locally.setToolTip("Check citations and measurements on this device. No AI calls.")
        self.btn_check_locally.setObjectName("primary")
        self.btn_check_locally.clicked.connect(self._run_local_review)
        bar.addWidget(self.btn_check_locally)
        self.rev_filter = QComboBox()
        self.rev_filter.setAccessibleName("Filter findings")
        self.rev_filter.addItem("All findings")
        for status in REVIEWER.CLAIM_STATUSES:
            if status != "stale":
                self.rev_filter.addItem(status.replace("_", " "), status)
        self.rev_filter.currentTextChanged.connect(self._render_review_findings)
        bar.addWidget(self.rev_filter)
        self.btn_return_pilot = QPushButton("Back to pilot")
        self.btn_return_pilot.hide()
        self.btn_return_pilot.clicked.connect(lambda: self.tabs.setCurrentIndex(3))
        self.rev_ms_path.textChanged.connect(self._sync_pilot_return)
        bar.addWidget(self.btn_return_pilot)
        bar.addStretch(1)
        self.btn_export_checked = QPushButton("Export draft")
        menu = QMenu(self.btn_export_checked)
        menu.addAction("Draft Markdown", lambda: self._export_checked("md"))
        if self._render_pdf:
            menu.addAction("Draft PDF · English", lambda: self._export_checked("pdf"))
        self.local_approval = menu.addAction("Approve local Markdown copy…", self._approve_local_copy)
        self.btn_export_checked.setMenu(menu)
        bar.addWidget(self.btn_export_checked)
        self.btn_export_review_md = QPushButton("Findings .md")
        self.btn_export_review_md.clicked.connect(lambda: self._export_review("markdown"))
        self.btn_export_review_json = QPushButton("Findings .json")
        self.btn_export_review_json.clicked.connect(lambda: self._export_review("json"))
        self.btn_export_review_md.hide()
        self.btn_export_review_json.hide()
        self.btn_export_findings = QPushButton("Export findings")
        export_menu = QMenu(self.btn_export_findings)
        export_menu.addAction("Markdown", self.btn_export_review_md.click)
        export_menu.addAction("JSON", self.btn_export_review_json.click)
        self.btn_export_findings.setMenu(export_menu)
        bar.addWidget(self.btn_export_findings)
        v.addLayout(bar)
        self.rev_status = _hint()
        v.addWidget(self.rev_status)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        left, lv = _column(split)
        lv.addWidget(_heading("Findings"))
        self.rev_findings = QListWidget()
        self.rev_findings.setAccessibleName("Manuscript findings")
        self.rev_findings.setWordWrap(True)
        self.rev_findings.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rev_findings.currentItemChanged.connect(self._show_finding_detail)
        lv.addWidget(self.rev_findings, 1)

        right, rv = _column(split)
        head = QHBoxLayout()
        head.addWidget(_heading("Evidence inspector"), 1)
        self.btn_rev_ai = QPushButton("Review with AI")
        self.btn_rev_ai.setToolTip("Preview a single passage and permitted excerpts before sending.")
        self.btn_rev_ai.clicked.connect(self._review_with_ai)
        head.addWidget(self.btn_rev_ai)
        self.btn_rev_edit = QPushButton("Edit passage")
        self.btn_rev_edit.clicked.connect(self._edit_finding)
        head.addWidget(self.btn_rev_edit)
        rv.addLayout(head)
        self.rev_location = QComboBox()
        self.rev_location.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.rev_location.setMinimumContentsLength(12)
        self.rev_location.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.rev_location.setAccessibleName("Open claim or evidence location")
        self.rev_location.currentIndexChanged.connect(self._show_review_location)
        self.rev_location.hide()
        rv.addWidget(self.rev_location)
        self.rev_inspector = _reader("Claim, evidence and review history")
        self.rev_inspector.setMinimumHeight(126)
        rv.addWidget(self.rev_inspector, 1)
        dec_row = QHBoxLayout()
        self.rev_reviewer_name = QLineEdit("researcher")
        self.rev_reviewer_name.setAccessibleName("Reviewer")
        self.rev_reviewer_name.setPlaceholderText("Reviewer")
        self.rev_decision_reason = QLineEdit()
        self.rev_decision_reason.setPlaceholderText("Reason (required to dismiss)")
        dec_row.addWidget(self.rev_reviewer_name, 1)
        dec_row.addWidget(self.rev_decision_reason, 2)
        rv.addLayout(dec_row)
        buttons = QHBoxLayout()
        self.btn_rev_confirm = QPushButton("Confirm issue")
        self.btn_rev_request = QPushButton("Request revision")
        self.btn_rev_dismiss = QPushButton("Dismiss")
        for button, decision in ((self.btn_rev_confirm, "confirm"), (self.btn_rev_request, "request_revision"),
                                 (self.btn_rev_dismiss, "dismiss")):
            button.clicked.connect(lambda _, d=decision: self._record_review_decision(d))
            buttons.addWidget(button)
        rv.addLayout(buttons)
        split.setSizes([320, 540])
        v.addWidget(split, 1)
        self.rev_ms_path.textChanged.connect(self._clear_review)
        self.rev_sources_path.textChanged.connect(self._clear_review)
        self.rev_sources_path.textChanged.connect(self._library_hashes.clear)
        self.rev_version.currentIndexChanged.connect(self._clear_review)
        self._clear_review()
        return page

    def _clear_review(self):
        self._review_report = None
        self._review_ms_sha = ""
        self._decisions = []
        self._assessments = []
        self.rev_findings.clear()
        self.rev_location.hide()
        self._review_detail = ""
        self.rev_inspector.clear()
        self.rev_inspector.setToolTip("")
        self.rev_inspector.setPlaceholderText("Select a finding to inspect the claim, source lines and decisions.")
        self.rev_status.setText("Browse for a manuscript, add Evidence in citation order, then check locally. No model requests.")
        self.rev_decision_reason.clear()
        self._sync_review_actions()

    def _sync_review_actions(self):
        for button in (self.btn_rev_confirm, self.btn_rev_request, self.btn_rev_dismiss, self.btn_rev_edit):
            button.setEnabled(bool(self._review_report and self.rev_findings.currentItem()))
        self.btn_rev_ai.setEnabled(bool(self._review_report and self.rev_findings.currentItem())
                                   and self.tasks.worker is None)
        version = self._review_report["version_id"] if self._review_report else ""
        pdf = self.rev_ms_path.text().strip().lower().endswith(".pdf")
        self.rev_version.setVisible(not pdf)
        self.btn_rev_edit.setVisible(not pdf)
        self.btn_rev_edit.setEnabled(not pdf and bool(self._review_report and self.rev_findings.currentItem()))
        self.btn_export_checked.setVisible(not pdf)
        self.btn_export_checked.setText("Export draft" if pdf else f"Export draft {version}".strip())
        self.btn_export_checked.setEnabled(not pdf and bool(self._review_report))
        self.local_approval.setVisible(bool(self._review_report and self.rev_version.currentIndex() == 0
                                            and self._review_report["manuscript_path"].startswith("notes/drafts/")))
        for button in (self.btn_export_review_md, self.btn_export_review_json, self.btn_export_findings):
            button.setEnabled(bool(self._review_report))

    def add_library_source(self, path, digest):
        try:
            paths = _paths(self.rev_sources_path.text())
        except csv.Error:
            self.rev_status.setText("Correct the evidence file list before adding a source.")
            return
        if path not in paths:
            paths.append(path)
        pinned = dict(self._library_hashes)
        self.rev_sources_path.setText(_format_paths(paths))
        self._library_hashes.update(pinned)
        self._library_hashes[path] = digest
        self._clear_review()
        self.rev_status.setText(f"Source [{paths.index(path)+1}] added locally. Check citation order before review.")

    def _review_inputs(self):
        path = self.rev_ms_path.text().strip()
        text, digest, sources = REVIEWER.load_review_documents(
            self._base, path, _paths(self.rev_sources_path.text()))
        for src in sources:
            if self._library_hashes.get(src.path, src.sha256) != src.sha256:
                raise ValueError("Library source changed. Refresh Projects and add it again.")
        if path.lower().endswith(".pdf"):
            return path, text, "pdf-" + digest, sources
        store = WRITER.DraftVersionStore.for_manuscript(self._base, path, text)
        current = store.current_version if self.rev_version.currentIndex() == 0 else None
        content = current["content"] if current else text
        project_results.verify_draft(self._base, path, content)
        return path, content, current["version_id"] if current else "v1", sources

    def _run_local_review(self):
        self._clear_review()
        if self._base is None:
            self.rev_status.setText("Select a workspace first.")
            return
        try:
            path, text, version, sources = self._review_inputs()
            report = REVIEWER.check_locally(text, sources, manuscript_path=path, version_id=version)
            self._decisions = REVIEWER.load_human_decisions(self._base, review_id=report["review_id"])
            self._assessments = ASSIST.load_assessments(self._base, report["review_id"])
        except (OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
            self.rev_status.setText(f"Local check failed · {exc}")
            return
        self._review_report = report
        self._review_ms_sha = report["manuscript_sha256"]
        summary = report["summary"]
        self.rev_status.setText(" · ".join([
            "Read-only PDF" if version.startswith("pdf-") else version, f"{summary['total_claims']} passages checked",
            f"{summary['issues_count']} high or medium issues" if sources else "Evidence not checked",
            *report["limitations"]]))
        self._render_review_findings()

    def _review_current(self):
        return self._validated_inputs() is not None

    def _validated_inputs(self):
        report = self._review_report
        if not report:
            return None
        try:
            path, text, version, sources = self._review_inputs()
            if (path == report["manuscript_path"] and version == report["version_id"]
                    and sha(text.encode()) == self._review_ms_sha
                    and [src.to_dict() for src in sources] == report["sources"]):
                return text, sources
        except (OSError, ValueError, KeyError, TypeError, csv.Error):
            pass
        self._clear_review()
        self.rev_status.setText("Review out of date. Check the manuscript and sources again.")
        return None

    def _render_review_findings(self):
        self.rev_findings.clear()
        if not self._review_report:
            return
        wanted = self.rev_filter.currentData()
        for f in sorted(self._review_report["findings"], key=lambda row: row["start"]):
            if self.rev_filter.currentIndex() and f["status"] != wanted:
                continue
            label = {"measurement_verified": "Number and unit match",
                     "citation_linked_needs_semantic_check": "Citation linked",
                     "evidence_needed": "Evidence needed"}.get(f["category"], f["category"].replace("_", " ").capitalize())
            excerpt = " ".join(f["claim"].split())
            location = f"Page {f['page']}" if f.get("page") else f"Line {f['line']}"
            item = QListWidgetItem(f"{location}   ·   {label}\n{excerpt[:94]}{'…' if len(excerpt)>94 else ''}")
            item.setData(Qt.UserRole, f)
            self.rev_findings.addItem(item)
        if self.rev_findings.count():
            self.rev_findings.setCurrentRow(0)
        else:
            self.rev_inspector.setPlainText("No findings match this filter.")
        self._sync_review_actions()

    def _show_finding_detail(self, current, _previous):
        self._sync_review_actions()
        self.rev_decision_reason.clear()
        self.rev_location.clear()
        self.rev_location.hide()
        if current is None or not self._review_report:
            self.rev_inspector.clear()
            return
        f = current.data(Qt.UserRole)
        location = f"Page {f['page']}" if f.get("page") else f"Line {f['line']}"
        self.rev_location.addItem("Overview", {})
        self.rev_location.addItem(f"Manuscript   ·   {location}", {"claim": True})
        status = "Number and unit match" if f["category"] == "measurement_verified" else f["status"].replace("_", " ")
        lines = [f"{f['severity'].upper()}   ·   {status}   ·   {location}",
                 "", f["claim"], "", f["reason"]]
        if f["suggestion"]:
            lines.append(f["suggestion"])
        for src in self._review_report["sources"]:
            if src["source_id"] not in f["source_ids"]:
                continue
            lines.extend(["", f"{src['source_id']}   ·   {src['path']}   ·   {src['scope'].replace('_',' ')}"])
            quotes = [q for q in f["source_quotes"] if q["source_id"] == src["source_id"]]
            if not quotes:
                self.rev_location.addItem(f"{src['source_id']}   ·   No exact match", {"source_id": src["source_id"]})
            for q in quotes:
                name = CHECKS.location_label(q)
                location = name[0].upper() + name[1:]
                if q.get("matched_unit"):
                    location += f"   ·   {q['matched_unit']}"
                self.rev_location.addItem(f"{src['source_id']}   ·   {location}", q)
                lines.append(f"{location}   ·   {q['quote']}")
        self.rev_location.setToolTip("Open the selected version at the exact passage or table cell.")
        self.rev_location.show()
        for row in self._assessments:
            if row["finding_id"] != f["finding_id"]:
                continue
            lines.extend(["", f"AI assessment   ·   {row['verdict']}   ·   {row['usage']['model']}"])
            lines.extend(k.capitalize() + "   ·   " + row[k] for k in ASSIST.REVIEW_FIELDS)
            if row.get("source_ids"):
                lines.append("Evidence   ·   " + ", ".join(row["source_ids"]))
        for d in self._decisions:
            if d.get("finding_id") == f["finding_id"]:
                lines.extend(["", f"{d['decision']} by {d['reviewer']}   ·   {d['decided_at'][:10]}", d.get("reason", "")])
        self.rev_inspector.setToolTip(f"{f['finding_id']} · {f['category']}")
        self._review_detail = "\n".join(lines)
        self.rev_inspector.setPlainText(self._review_detail)

    def _show_review_location(self, index):
        item = self.rev_findings.currentItem()
        if index < 0 or not item or not self._review_report:
            return
        if index == 0:
            if hasattr(self, "_review_detail"):
                self.rev_inspector.setPlainText(self._review_detail)
            return
        target = self.rev_location.itemData(index)
        checked = self._validated_inputs()
        if not checked:
            return
        manuscript, sources = checked
        finding = item.data(Qt.UserRole)
        if target.get("claim"):
            text, a, b = manuscript, finding["start"], finding["end"]
            expected = finding["claim"]
        else:
            src = next((s for s in sources if s.source_id == target["source_id"]), None)
            if not src:
                return
            text = src.text
            if "start" not in target:
                self.rev_inspector.setPlainText("No exact match. Source preview\n\n" + text[:5000])
                return
            a, b = target["start"], target["end"]
            expected = target["matched_text"]
        if not 0 <= a < b <= len(text) or text[a:b] != expected:
            self.rev_inspector.setPlainText("This location could not be verified. Check again.")
            return
        left = max(0, a - 2200)
        excerpt = text[left:b + 2200].replace("\f", "\n")
        self.rev_inspector.setPlainText(excerpt)
        cursor = self.rev_inspector.textCursor()
        cursor.setPosition(len(excerpt[:a-left].encode("utf-16-le")) // 2)
        cursor.setPosition(len(excerpt[:b-left].encode("utf-16-le")) // 2, QTextCursor.KeepAnchor)
        self.rev_inspector.setTextCursor(cursor)
        self.rev_inspector.centerCursor()

    def _review_with_ai(self):
        item = self.rev_findings.currentItem()
        if not item or not self._review_current():
            return
        report = self._review_report
        finding = item.data(Qt.UserRole)
        try:
            preview, omitted = ASSIST.prepare_review(self._base, report, finding,
                                                      latest=self.rev_version.currentIndex() == 0)

            def deliver(response):
                if (not self._review_current() or report["review_id"] != self._review_report["review_id"]):
                    raise ValueError("The draft or evidence changed. Assessment not applied.")
                record = ASSIST.assessment(response, preview, report, finding)
                self._assessments = ASSIST.save_assessment(self._base, record)
                self._show_finding_detail(self.rev_findings.currentItem(), None)
                usage = f"{response.actual_tokens:,} tokens" if response.actual_tokens is not None else "tokens unknown"
                self.rev_status.setText(f"AI assessment saved   ·   1 request   ·   {usage}   ·   Awaiting human review")

            self.tasks.request(preview, omitted, deliver, self.rev_status, disable=(
                self.rev_findings, self.rev_ms_path, self.rev_sources_path, self.rev_version,
                self.rev_filter, self.btn_check_locally))
        except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
            self.rev_status.setText(f"Cannot prepare review · {exc}")

    def _record_review_decision(self, decision):
        item = self.rev_findings.currentItem()
        if item is None or not self._review_current():
            return
        f = item.data(Qt.UserRole)
        try:
            entry = REVIEWER.record_human_decision(
                self._base, manuscript_sha256=self._review_ms_sha,
                review_id=self._review_report["review_id"], finding_id=f["finding_id"],
                decision=decision, reviewer=self.rev_reviewer_name.text(),
                reason=self.rev_decision_reason.text())
        except (OSError, ValueError, RuntimeError) as exc:
            self.rev_status.setText(f"Could not save decision · {exc}")
            return
        self._decisions.append(entry)
        self.rev_status.setText(f"Decision saved for line {f['line']}.")
        self._show_finding_detail(item, None)

    def _export_checked(self, fmt):
        if self.rev_ms_path.text().strip().lower().endswith(".pdf") or not self._review_current():
            return
        try:
            path, text, version, _ = self._review_inputs()
            if version != self._review_report["version_id"] or sha(text.encode()) != self._review_ms_sha:
                raise ValueError("Manuscript changed. Check it again before export.")
            self._save_draft(path, version, text, fmt, self.rev_status)
        except (OSError, ValueError, TypeError, RuntimeError, KeyError, csv.Error) as exc:
            self.rev_status.setText(f"Export failed · {exc}")

    def _ask_local_reviewer(self, text, binding):
        dialog = QDialog(self)
        dialog.setWindowTitle("Approve a local Markdown copy")
        dialog.resize(700, 540)
        layout = QVBoxLayout(dialog)
        count = len(binding["evidence_sha256"])
        evidence = f"{count} evidence files" if count else "No external evidence checked"
        layout.addWidget(QLabel(f"{binding['project_id']} · {binding['version_id']} · {evidence}"))
        reader = _reader("Full text of the local copy")
        reader.setPlainText(text)
        layout.addWidget(reader, 1)
        explanation = QLabel("Your name and decision will be saved alongside this exact text. "
                             "This records your review only. No sharing or submission is authorized.")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        name = QLineEdit()
        name.setAccessibleName("Name of the approving reviewer")
        name.setPlaceholderText("Enter your name to approve this version")
        name.setMaxLength(120)
        layout.addWidget(name)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        approve = buttons.addButton("Approve and save locally", QDialogButtonBox.AcceptRole)
        approve.setEnabled(False)
        approve.setAutoDefault(False)
        name.textChanged.connect(lambda value: approve.setEnabled(bool(value.strip())))
        buttons.button(QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        try:
            return name.text().strip() if dialog.exec() == QDialog.Accepted else ""
        finally:
            dialog.deleteLater()

    def _approve_local_copy(self):
        base, report, decisions = self._base, self._review_report, list(self._decisions)
        if not report or self.rev_version.currentIndex() != 0:
            return
        try:
            text, binding = project_signoff.preview(base, report, decisions)
            reviewer = self._ask_local_reviewer(text, binding)
            if not reviewer:
                return
            if self._base != base or self._review_report is not report or self._decisions != decisions:
                raise ValueError("The open review changed. Check the latest version again.")
            folder = project_signoff.save(base, report, decisions, binding, reviewer)
            self.rev_status.setText(f"Local approval saved · {folder}/report.md and approval.json")
        except (OSError, ValueError, TypeError, RuntimeError, KeyError, csv.Error) as exc:
            self.rev_status.setText(f"Approval blocked · {exc}")

    def _export_review(self, fmt):
        if not self._review_current():
            return
        try:
            decisions = REVIEWER.load_human_decisions(self._base, review_id=self._review_report["review_id"])
            assessments = ASSIST.load_assessments(self._base, self._review_report["review_id"])
            content = REVIEWER.export_review_report(self._review_report, decisions, fmt=fmt, assessments=assessments)
            name = "review_report.md" if fmt == "markdown" else "review_report.json"
            out = _save_copy(self._base, name, content.encode())
            self.rev_status.setText(f"Saved {out} in this workspace.")
        except (OSError, ValueError, RuntimeError) as exc:
            self.rev_status.setText(f"Could not export · {exc}")

    def _edit_finding(self):
        item = self.rev_findings.currentItem()
        if not item or not self._review_current():
            return
        f = item.data(Qt.UserRole)
        report = self._review_report
        if report["manuscript_path"].lower().endswith(".pdf"):
            return
        self.w_ms_path.setText(report["manuscript_path"])
        self._load_writing_store()
        if not self._draft_store:
            self.rev_status.setText(self.w_status.text())
            return
        current = self._draft_store.current_version
        if (current["version_id"] != report["version_id"] or current["sha256"] != self._review_ms_sha
                or current["content"][f["start"]:f["end"]] != f["claim"]):
            self.rev_status.setText("Check the latest edit before revising this passage.")
            return
        self.tabs.setCurrentIndex(1)
        self.w_mode.setCurrentIndex(1)
        cursor = self.w_reader.textCursor()
        positions = [len(current["content"][:i].encode("utf-16-le")) // 2 for i in (f["start"], f["end"])]
        cursor.setPosition(positions[0])
        cursor.setPosition(positions[1], QTextCursor.KeepAnchor)
        self.w_reader.setTextCursor(cursor)
        self.w_reader.centerCursor()
        if self._span != (f["start"], f["end"]):
            self.w_status.setText("Could not locate this passage. Select the text manually.")
            return
        self._linked_finding = {**f, "review_id": report["review_id"]}
        self.w_reason.setText(f["suggestion"])
        self.w_proposed_text.setFocus()

    def _build_writing_tab(self):
        page = QWidget()
        v = QVBoxLayout(page)
        form = QFormLayout()
        self.w_ms_path = QLineEdit("draft.md")
        row = self._file_row(form, "Draft", self.w_ms_path)
        self.btn_w_load = QPushButton("Open")
        self.btn_w_load.clicked.connect(self._load_writing_store)
        self.btn_w_undo = QPushButton("Undo")
        self.btn_w_undo.clicked.connect(lambda: self._commit_edit("undo"))
        self.btn_w_export = QPushButton("Export Markdown")
        self.btn_w_export.clicked.connect(lambda: self._export_version("md"))
        self.btn_w_pdf = QPushButton("Draft PDF")
        self.btn_w_pdf.setToolTip("Save the selected English draft in workspace exports. No translation or model calls.")
        self.btn_w_pdf.clicked.connect(lambda: self._export_version("pdf"))
        self.btn_w_export.hide()
        self.btn_w_pdf.hide()
        self.btn_w_formats = QPushButton("Export")
        menu = QMenu(self.btn_w_formats)
        menu.setToolTipsVisible(True)
        menu.addAction("Markdown", self.btn_w_export.click)
        if self._render_pdf is not None:
            menu.addAction("Draft PDF · English", self.btn_w_pdf.click)
        self.w_formats = {}
        for key, title in (("zip", "LaTeX project (.zip)"), ("bib", "BibTeX"), ("ris", "RIS")):
            self.w_formats[key] = menu.addAction(title, lambda _=False, k=key: self._export_version(k))
        menu.addSeparator()
        menu.addAction("Attach bibliography…", self._choose_bibliography)
        menu.aboutToShow.connect(self._refresh_formats)
        self.btn_w_formats.setMenu(menu)
        for button in (self.btn_w_load, self.btn_w_undo, self.btn_w_formats):
            row.addWidget(button)
        v.addLayout(form)
        self.w_status = _hint()
        v.addWidget(self.w_status)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        left, lv = _column(split)
        history = QHBoxLayout()
        self.w_mode = QTabBar()
        self.w_mode.addTab("Preview")
        self.w_mode.addTab("Markdown")
        self.w_mode.setAccessibleName("Draft view")
        self.w_mode.setExpanding(False)
        history.addWidget(self.w_mode, 1)
        self.btn_w_history = QPushButton("History")
        self.btn_w_history.setCheckable(True)
        history.addWidget(self.btn_w_history)
        self.btn_w_recheck = QPushButton("Recheck")
        self.btn_w_recheck.clicked.connect(self._recheck)
        history.addWidget(self.btn_w_recheck)
        lv.addLayout(history)
        self.w_versions = QListWidget()
        self.w_versions.setAccessibleName("Draft versions")
        self.w_versions.setMaximumHeight(100)
        self.w_versions.setMinimumHeight(60)
        self.w_versions.currentItemChanged.connect(self._preview_version)
        lv.addWidget(self.w_versions)
        self.w_versions.hide()
        self.btn_w_history.toggled.connect(self.w_versions.setVisible)
        self.w_reader = _reader("Select a passage in the current draft")
        self.w_reader.setMinimumHeight(155)
        self.w_reader.setPlaceholderText("Open a draft and select the passage to revise.")
        self.w_reader.selectionChanged.connect(self._select_passage)
        self.w_preview = DraftPreview()
        self.w_preview.selectionChanged.connect(self._select_preview)
        self.w_views = QStackedWidget()
        self.w_views.addWidget(self.w_preview)
        self.w_views.addWidget(self.w_reader)
        self.w_mode.currentChanged.connect(self.w_views.setCurrentIndex)
        lv.addWidget(self.w_views, 1)
        right, rv = _column(split)
        edit_bar = QHBoxLayout()
        edit_bar.addWidget(_heading("Edit passage"), 1)
        self.btn_w_pending = QPushButton("Pending")
        self.btn_w_pending.setToolTip("Resume a saved comparison for this version.")
        self.btn_w_pending.clicked.connect(self._restore_pending)
        self.btn_w_pending.hide()
        edit_bar.addWidget(self.btn_w_pending)
        rv.addLayout(edit_bar)
        self.w_target_text = QLineEdit()
        self.w_target_text.setMaxLength(2 * 1024 * 1024)
        self.w_target_text.setPlaceholderText("Select in the draft or enter a unique excerpt")
        self.w_target_text.setAccessibleName("Original passage")
        rv.addWidget(self.w_target_text)
        self.w_proposed_text = QPlainTextEdit()
        self.w_proposed_text.setObjectName("passage")
        self.w_proposed_text.setMinimumHeight(90)
        self.w_proposed_text.setAccessibleName("Replacement")
        self.w_proposed_text.setPlaceholderText("Select text in the draft, then edit it here.")
        rv.addWidget(self.w_proposed_text, 1)
        self.w_reason = QLineEdit()
        self.w_reason.setPlaceholderText("Optional note or review request")
        rv.addWidget(self.w_reason)
        actions = QHBoxLayout()
        self.btn_w_suggest = QPushButton("Suggest revision")
        self.btn_w_suggest.setToolTip("Select a task and review the exact passage before sending it to a model.")
        menu = QMenu(self.btn_w_suggest)
        for task in ASSIST.REVISION_TASKS:
            menu.addAction(task, lambda _=False, t=task: self._suggest_revision(t))
        self.btn_w_suggest.setMenu(menu)
        actions.addWidget(self.btn_w_suggest)
        self.btn_w_compare = QPushButton("Compare")
        self.btn_w_compare.clicked.connect(self._compare_writing_proposal)
        self.btn_w_accept = QPushButton("Accept edit")
        self.btn_w_accept.setObjectName("primary")
        self.btn_w_accept.clicked.connect(lambda: self._commit_edit("accept"))
        self.btn_w_reject = QPushButton("Reject")
        self.btn_w_reject.clicked.connect(lambda: self._commit_edit("reject"))
        actions.addWidget(self.btn_w_compare)
        rv.addLayout(actions)
        self.w_diff = _reader("Comparison and risk indicators")
        self._diff_colors = _DiffColors(self.w_diff.document())
        self.w_diff.setPlaceholderText("Compare to see changes in numbers, units, citations and claims.")
        rv.addWidget(self.w_diff, 1)
        edit_bar.addWidget(self.btn_w_reject)
        edit_bar.addWidget(self.btn_w_accept)
        right.setMinimumWidth(290)
        split.setSizes([740, 340])
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        v.addWidget(split, 1)
        self.w_ms_path.textChanged.connect(self._clear_writing)
        self.w_target_text.textChanged.connect(self._reset_target)
        self.w_proposed_text.textChanged.connect(self._invalidate_proposal)
        self.w_reason.textChanged.connect(self._invalidate_proposal)
        self._clear_writing()
        return page

    def _invalidate_proposal(self):
        self._active_proposal = None
        self.w_reason.setToolTip("")
        self.btn_w_accept.setEnabled(False)
        self.btn_w_reject.setEnabled(False)
        self.btn_w_accept.hide()
        self.btn_w_reject.hide()
        self.w_diff.clear()
        self.w_diff.hide()

    def _reset_target(self):
        self._span = self._linked_finding = None
        self.btn_w_suggest.setEnabled(False)
        self.w_target_text.show()
        self._invalidate_proposal()

    def _clear_writing(self):
        self._draft_store = None
        self.w_versions.clear()
        self._preview_version(None)
        self.w_status.setText("Edits are saved in local history. The original file stays unchanged.")

    def open_report_history(self, path, text):
        """Returning to a report should not discard text in the edit box."""
        same = (self.w_ms_path.text().strip() == path and self._draft_store
                and self._draft_store.versions[0]["content"] == text)
        self.tabs.setCurrentIndex(1)
        if same:
            return
        if self.w_proposed_text.toPlainText() or self.w_reason.text().strip():
            answer = QMessageBox.question(self, "Open another draft?",
                "Discard the unsaved passage in Writing and open the selected report history?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self.w_ms_path.setText(path)
        self._load_writing_store()

    def _load_writing_store(self):
        self._clear_writing()
        if not self._base:
            self.w_status.setText("Select a workspace first.")
            return
        try:
            path = self.w_ms_path.text().strip()
            if path.lower().endswith(".pdf"):
                raise ValueError("PDF is read-only. Open it in Reviewer or choose a text draft.")
            text, _, _ = REVIEWER.load_manuscript_and_sources(self._base, path)
            store = WRITER.DraftVersionStore.for_manuscript(self._base, path, text)
            store.initialize(text, note="Original file")
            self._draft_store = store
            self._render_writing_versions()
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            self.w_status.setText(f"Could not open history · {exc}")

    def _render_writing_versions(self):
        self.w_versions.clear()
        for ver in reversed(self._draft_store.versions):
            item = QListWidgetItem(f"{ver['version_id']}   ·   {ver['note'] or ver['origin']}")
            item.setData(Qt.UserRole, ver["version_id"])
            self.w_versions.addItem(item)
        self.w_versions.setCurrentRow(0)

    def _preview_version(self, item, previous=None):
        self._reset_target()
        self.w_reader.clear()
        self.w_preview.clear()
        self.w_target_text.clear()
        self.w_proposed_text.clear()
        self.w_reason.clear()
        ver = self._draft_store.get_version(item.data(Qt.UserRole)) if item and self._draft_store else None
        editable = bool(ver and ver == self._draft_store.current_version)
        for field in (self.w_target_text, self.w_proposed_text, self.w_reason, self.btn_w_compare):
            field.setEnabled(editable)
        self.btn_w_pending.setVisible(bool(editable and self._draft_store.pending_proposals))
        self.btn_w_history.setEnabled(bool(ver))
        self.btn_w_history.setText("History" + (f" · {ver['version_id']}" if ver else ""))
        self.btn_w_undo.setEnabled(editable and bool(ver["parent_version_id"]))
        self.btn_w_recheck.setEnabled(editable)
        self.btn_w_export.setEnabled(bool(ver))
        self.btn_w_pdf.setEnabled(bool(ver))
        suffix = f" · {ver['version_id']}" if ver else ""
        self.btn_w_export.setText("Markdown" + suffix)
        self.btn_w_export.setToolTip("Save this version in workspace exports.")
        self.btn_w_pdf.setText("Draft PDF" + suffix)
        self.btn_w_formats.setText("Export" + suffix)
        self.btn_w_formats.setEnabled(bool(ver))
        if ver:
            self.w_reader.setPlainText(ver["content"])
            available = self.w_preview.display(ver["content"])
            if not available:
                self.w_mode.setCurrentIndex(1)
            self.w_mode.setTabEnabled(0, available)
            self.w_mode.setTabToolTip(0, "" if available else "Use Markdown for long drafts.")
            self.w_status.setText(f"{ver['version_id']}   ·   " + (
                "Current draft · Select text to edit. Changes need review." if editable
                else "Earlier version · Read only. Select the newest version to edit."))
            if ver["parent_version_id"]:
                before = self._draft_store.get_version(ver["parent_version_id"])
                self._show_diff(WRITER.compare_excerpts(before["content"], ver["content"]))

    def _show_diff(self, diff):
        flags = [key for key in ("numbers_changed", "units_changed", "citations_changed",
                 "tables_changed", "formulas_changed", "claim_strength_increased") if diff.get(key)]
        if diff.get("claim_strength_changed") and not diff.get("claim_strength_increased"):
            flags.append("claim_strength_changed")
        if diff.get("approved_transfer"):
            flags.append("verified_approved_table")
        elif diff.get("measurements_locked"):
            flags.append("approved_data_locked")
        summary = " · ".join(key.replace("_", " ").capitalize() for key in flags)
        lines = [summary or "No risk flags detected"]
        for line in diff["unified_diff"].splitlines()[2:]:
            if line.startswith("@@"):
                lines.append("")
            elif line.startswith(("-", "+")):
                lines.append(("− " if line[0] == "-" else "+ ") + line[1:])
            else:
                lines.append(line)
        self.w_diff.setPlainText("\n".join(lines))
        self.w_diff.show()

    def _select_preview(self):
        if not self.w_preview.textCursor().hasSelection() or not self.w_target_text.isEnabled():
            return
        raw = self.w_preview.selection_in(self.w_reader)
        if raw is None:
            self._reset_target()
            self.w_target_text.clear()
            self.w_status.setText("Selection includes hidden markup. Select the exact passage in Markdown.")
            return
        self.w_reader.setTextCursor(raw)

    def _select_passage(self):
        cursor = self.w_reader.textCursor()
        if not self._draft_store or not self.w_target_text.isEnabled() or not cursor.hasSelection():
            return
        text = self._draft_store.current_version["content"]
        utf16 = text.encode("utf-16-le")
        start, end = (len(utf16[:i*2].decode("utf-16-le")) for i in (cursor.selectionStart(), cursor.selectionEnd()))
        if text[start:end] != cursor.selectedText().replace("\u2029", "\n"):
            self._reset_target()
            self.w_target_text.clear()
            self.w_status.setText("Selection could not be verified. Select a different range.")
            return
        self._reset_target()
        self.w_target_text.setText(text[start:end])
        self._span = (start, end)
        self.w_target_text.hide()
        self.btn_w_suggest.setEnabled(self.tasks.worker is None)
        self.w_proposed_text.setPlainText(text[start:end])
        self.w_reason.clear()

    def _check_origin(self):
        _, digest, _ = REVIEWER.load_manuscript_and_sources(self._base, self.w_ms_path.text().strip())
        if digest != self._draft_store.versions[0]["sha256"]:
            raise ValueError("Original file changed. Reopen the draft.")
        if self._linked_finding and (not self._review_current()
                                     or self._review_report["review_id"] != self._linked_finding["review_id"]):
            raise ValueError("Evidence changed. Check the passage again.")

    def _suggest_revision(self, task):
        if not self._draft_store or not self._span or self.tasks.worker is not None:
            self.w_status.setText("Select an editable passage first.")
            return
        try:
            self._check_origin()
            store, span = self._draft_store, self._span
            draft = store.current_version
            note = self.w_reason.text().strip()
            initial = self.w_proposed_text.toPlainText()
            if initial != draft["content"][span[0]:span[1]]:
                choice = QMessageBox.question(self, "Replace the current edit?",
                    "Use the selected draft passage for a new suggestion? The current replacement will be discarded.",
                    QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
                if choice != QMessageBox.Yes:
                    return
            call, omitted = ASSIST.prepare_revision(self._base, self.w_ms_path.text().strip(),
                draft, *span, task, note, report=self._review_report, finding=self._linked_finding)

            def deliver(response):
                if (store is not self._draft_store or span != self._span
                        or draft != store.current_version or self.w_proposed_text.toPlainText() != initial
                        or self.w_reason.text().strip() != note):
                    raise ValueError("Selection changed. Kept the current edit.")
                self._check_origin()
                replacement = response.content.strip()
                if not replacement or len(replacement) > 32000:
                    raise ValueError("This suggestion is empty or too long.")
                if replacement == initial:
                    self.w_status.setText("The model proposed no change.")
                    return
                self.w_proposed_text.setPlainText(replacement)
                ids = tuple(dict.fromkeys(e["source"] for e in json.loads(call.data)["evidence"]))
                reason = task + (f" · {note}" if note else "") + f" · {response.model}"
                self._compare_writing_proposal(origin="assistant", allowed=ids, reason=reason)

            self.tasks.request(call, omitted, deliver, self.w_status, disable=(
                self.w_ms_path, self.btn_w_load, self.w_versions, self.w_proposed_text, self.w_reason,
                self.w_reader, self.w_preview, self.btn_w_undo, self.btn_w_compare))
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            self.w_status.setText(f"Cannot prepare suggestion · {exc}")

    def _restore_pending(self):
        if not self._draft_store:
            return
        try:
            self._check_origin()
            proposals = self._draft_store.pending_proposals
            if not proposals:
                raise ValueError("No pending proposal for this version.")
            proposal = proposals[-1]
            linked = None
            if proposal.issue_id:
                if not self._review_current():
                    raise ValueError("Recheck this manuscript and its evidence before resuming the proposal.")
                report = self._review_report
                linked = next(({**f, "review_id": report["review_id"]} for f in report["findings"]
                               if report["review_id"] + ":" + f["finding_id"] == proposal.issue_id), None)
                if not linked:
                    raise ValueError("The proposal refers to a different review.")
            self.w_target_text.setText(proposal.original_excerpt)
            self._span = (proposal.start, proposal.end)
            self._linked_finding = linked
            self.w_target_text.hide()
            self.w_proposed_text.setPlainText(proposal.proposed_excerpt)
            self.w_reason.setText(proposal.reason)
            self._show_proposal(proposal, self._draft_store.compare_proposal(proposal))
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self.w_status.setText(f"Cannot resume comparison · {exc}")

    def _compare_writing_proposal(self, _checked=False, *, origin="manual", allowed=None, reason=""):
        self._invalidate_proposal()
        if not self._draft_store:
            return
        content = self._draft_store.current_version["content"]
        if self._span:
            start, end = self._span
        else:
            target = self.w_target_text.text()
            start = content.find(target)
            if not target or start < 0 or content.find(target, start + 1) >= 0:
                self.w_status.setText("Select the exact passage in the draft. Typed text must match only once.")
                return
            end = start + len(target)
        proposed = self.w_proposed_text.toPlainText()
        if proposed == content[start:end]:
            self.w_status.setText("Change the replacement text before comparing.")
            return
        try:
            self._check_origin()
            f = self._linked_finding or {}
            issue = f"{self._review_report['review_id']}:{f['finding_id']}" if f else ""
            prop = self._draft_store.create_proposal(
                start=start, end=end, proposed_excerpt=proposed, origin=origin,
                issue_id=issue, allowed_source_ids=allowed or (),
                reason=reason or self.w_reason.text().strip() or "Manual revision")
            diff = self._draft_store.compare_proposal(prop)
        except (OSError, ValueError, RuntimeError) as exc:
            self.w_status.setText(f"Could not compare · {exc}")
            return
        self._show_proposal(prop, diff)

    def compare_transfer(self, proposal):
        """Open a saved, scoped proposal without copying it into the original file."""
        self.tabs.setCurrentIndex(1)
        self.w_versions.setCurrentRow(0)
        self.w_mode.setCurrentIndex(1)
        self._reset_target()
        self.w_target_text.setText(proposal.original_excerpt)
        self.w_target_text.hide()
        self._span = proposal.start, proposal.end
        self.w_proposed_text.setPlainText(proposal.proposed_excerpt)
        self.w_reason.setText(proposal.reason)
        self._show_proposal(proposal, self._draft_store.compare_proposal(proposal))

    def _show_proposal(self, prop, diff):
        self._active_proposal = prop
        self.w_reason.setCursorPosition(0)
        self.w_reason.setToolTip(prop.reason)
        self._show_diff(diff)
        self.btn_w_pending.hide()
        self.btn_w_accept.show()
        self.btn_w_reject.show()
        locked = not diff.get("approved_transfer") and (diff.get("measurements_locked") or diff["tables_changed"])
        self.btn_w_accept.setEnabled(not locked)
        self.btn_w_reject.setEnabled(True)
        self.w_status.setText("Approved measurements and tables are locked. Return to data approval." if locked
                              else f"Compared with {prop.base_version_id}. Accept to create a new draft version.")

    def _commit_edit(self, action):
        if not self._draft_store:
            return
        try:
            self._check_origin()
            if action == "undo":
                ver = self._draft_store.undo()
            elif action == "accept":
                ver = self._draft_store.accept_proposal(self._active_proposal)
            else:
                self._draft_store.reject_proposal(self._active_proposal, reason=self.w_reason.text())
                self._reset_target()
                self.w_target_text.clear()
                self.w_proposed_text.clear()
                self.w_reason.clear()
                self.btn_w_pending.setVisible(bool(self._draft_store.pending_proposals))
                self.w_status.setText("Proposal rejected. The draft is unchanged.")
                return
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            # Keep the comparison available for dismissal if evidence or approval
            # changed. Reopening a pending edit always revalidates it before acceptance.
            if self._active_proposal and action == "accept":
                self.btn_w_accept.setEnabled(False)
            else:
                self._invalidate_proposal()
            self.w_status.setText(f"Change blocked · {exc}")
            return
        self._render_writing_versions()
        self.w_status.setText(f"Saved {ver['version_id']} · Check the new version before using it.")
        if self._review_report and self._review_report["manuscript_path"] == self.w_ms_path.text().strip():
            self._clear_review()
            self.rev_status.setText("Draft changed. Check the latest edit to refresh findings.")

    def _recheck(self):
        self.open_latest_review(self.w_ms_path.text().strip())

    def open_latest_review(self, path):
        """Use the same saved evidence order from Writing and the project's Review step."""
        if path != self.rev_ms_path.text().strip():
            self.rev_sources_path.clear()
        self.rev_ms_path.setText(path)
        self.rev_filter.setCurrentIndex(0)
        self.rev_version.setCurrentIndex(0)
        self.tabs.setCurrentIndex(0)
        try:
            text, _, _ = REVIEWER.load_manuscript_and_sources(self._base, path)
            store = WRITER.DraftVersionStore.for_manuscript(self._base, path, text)
            version = store.current_version or {}
            paths = version.get("evidence_paths", [])
            if paths or any(v.get("evidence_paths") for v in store.versions):
                self.rev_sources_path.setText(_format_paths(paths))
                self._library_hashes.clear()
                self._library_hashes.update(zip(paths, version.get("evidence_hashes", [])))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            self._clear_review()
            self.rev_status.setText(f"Cannot open the latest edit · {exc}")
            return
        self._run_local_review()

    def _selected_draft(self):
        item = self.w_versions.currentItem()
        if not item or not self._draft_store:
            raise ValueError("Choose a draft version.")
        return self.w_ms_path.text().strip(), self._draft_store.get_version(item.data(Qt.UserRole))

    def _refresh_formats(self):
        try:
            path, version = self._selected_draft()
            for key, action in self.w_formats.items():
                reason = EXPORTS.blocked_reason(self._base, path, version, key)
                action.setEnabled(not reason)
                action.setToolTip(reason or f"Save a local copy of {version['version_id']}.")
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self.w_status.setText(str(exc))

    def _choose_bibliography(self):
        try:
            path, version = self._selected_draft()
            base = self._base
            filename, _ = QFileDialog.getOpenFileName(self, "Choose references in citation order",
                str(base), "Bibliography (*.bib *.ris *.json)")
            if not filename:
                return
            source = Path(filename)
            data = read_bytes(unlinked(source.parent, source.name))
            citations = EXPORTS.inspect_catalog(data, version)
            if not citations:
                raise ValueError("No numbered citations in this version.")
            external = not source.is_relative_to(base)
            message = ("Copy this bibliography into the workspace and attach it" if external else "Attach this bibliography")
            message += f" to {version['version_id']} in file order?\n\n"
            message += "\n".join(f"[{i}] {title[:100]}" for i, title in citations[:8])
            if len(citations) > 8:
                message += f"\n… and {len(citations) - 8} more."
            confirm = QMessageBox(self)
            confirm.setWindowTitle("Check citation order")
            confirm.setTextFormat(Qt.PlainText)
            confirm.setText(message)
            confirm.setDetailedText("\n".join(f"[{i}] {title}" for i, title in citations))
            confirm.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
            confirm.setDefaultButton(QMessageBox.Cancel)
            if confirm.exec() != QMessageBox.Yes:
                return
            if self._base != base or self._selected_draft() != (path, version):
                raise ValueError("The selected version changed.")
            if external:
                relative = f"notes/references/{sha(data)[:16]}-{source.name}"
                _save_copy(base, relative, data, reuse=True)
            else:
                relative = source.relative_to(base).as_posix()
            EXPORTS.bind(base, path, version, relative, sha(data))
            self.w_status.setText(f"Attached {len(citations)} cited entries to {version['version_id']}.")
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            self.w_status.setText(f"Cannot attach bibliography · {exc}")

    def _export_version(self, fmt="md"):
        try:
            path, version = self._selected_draft()
            if fmt in ("md", "pdf"):
                EXPORTS.verify(self._base, path, version)
                self._save_draft(path, version["version_id"], version["content"], fmt, self.w_status)
            else:
                data = EXPORTS.render(self._base, path, version, fmt)
                name = _save_copy(self._base, f"exports/{Path(path).stem}-{version['version_id']}.{fmt}", data)
                self.w_status.setText(f"Saved {name} in this workspace. Draft only.")
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            self.w_status.setText(f"Export blocked · {exc}")

    def _save_draft(self, path, version_id, text, fmt, status):
        stem = Path(path).stem
        try:
            data = text.encode()
            if fmt == "pdf":
                # Render privately before using the same no-overwrite workspace copy as Markdown.
                with tempfile.TemporaryDirectory() as directory:
                    output = Path(directory) / "draft.pdf"
                    self._render_pdf(text, str(output))
                    data = output.read_bytes()
            name = _save_copy(self._base, f"exports/{stem}-{version_id}.{fmt}", data)
            status.setText(f"Saved {name} in this workspace. Export does not approve a manuscript.")
        except (OSError, ValueError, RuntimeError) as exc:
            status.setText(f"Export failed · {exc}")

    # ========================= R4: Selective Rerun Tab =========================
    def _build_rerun_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(6)

        self._retry_plan = None
        self.r_run_combo = QComboBox()
        self.r_run_combo.setMinimumContentsLength(12)
        self.r_run_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.r_run_combo.setAccessibleName("Saved run")
        self.r_change_kind = QComboBox()
        self.r_change_kind.setAccessibleName("What changed")
        for key, label in (
                ("review_only", "Review the saved draft"),
                ("rewrite", "Rewrite and review"),
                ("prose_edit", "Edited a passage"),
                ("measurement_change", "Changed a measurement"),
                ("source_change", "Changed a source"),
                ("recipient_or_consent_change", "Changed sharing"),
                ("unknown", "Other changes")):
            self.r_change_kind.addItem(label, key)
        choice = QHBoxLayout()
        choice.addWidget(self.r_run_combo, 3)
        choice.addWidget(self.r_change_kind, 2)
        self.btn_r_preview = QPushButton("Preview")
        self.btn_r_preview.clicked.connect(self._run_rerun_preview)
        choice.addWidget(self.btn_r_preview)
        v.addLayout(choice)
        self.lbl_r_impact = QLabel()
        self.lbl_r_impact.setObjectName("hint")
        self.lbl_r_impact.setWordWrap(True)
        self.lbl_r_impact.setTextFormat(Qt.PlainText)
        v.addWidget(self.lbl_r_impact)
        self.r_preview_out = QPlainTextEdit()
        self.r_preview_out.setAccessibleName("Scope, permissions and cost")
        self.r_preview_out.setReadOnly(True)
        v.addWidget(self.r_preview_out, 1)
        bar = QHBoxLayout()
        self.r_status = QLabel()
        self.r_status.setWordWrap(True)
        self.r_status.setTextFormat(Qt.PlainText)
        bar.addWidget(self.r_status, 1)
        self.btn_r_edits = QPushButton("Check latest draft")
        self.btn_r_edits.clicked.connect(self._review_edited_draft)
        bar.addWidget(self.btn_r_edits)
        self.btn_r_start = QPushButton("Confirm rerun…")
        self.btn_r_start.setObjectName("primary")
        self.btn_r_start.clicked.connect(self._request_rerun)
        bar.addWidget(self.btn_r_start)
        v.addLayout(bar)
        self.r_change_kind.currentIndexChanged.connect(self._update_change_impact)
        self.r_run_combo.currentIndexChanged.connect(self._invalidate_rerun)
        self._update_change_impact()
        return w

    def _invalidate_rerun(self):
        self._retry_plan = None
        self.r_preview_out.clear()
        self.r_status.clear()
        self.btn_r_start.setEnabled(False)
        self.btn_r_edits.setEnabled(bool(self.r_run_combo.currentData()))

    def _refresh_rerun_runs(self) -> None:
        previous = self.r_run_combo.currentData()
        self._invalidate_rerun()
        self.r_run_combo.clear()
        self.r_run_combo.setPlaceholderText("No saved runs")
        self.r_preview_out.setPlaceholderText("No runs with saved checkpoints in this workspace.")
        self.btn_r_preview.setEnabled(False)
        if self._base is None:
            return
        try:
            runs_root = unlinked(self._base, "runs")
            if not runs_root.is_dir():
                return
            for entry in sorted(runs_root.iterdir(), key=lambda p: p.name):
                try:
                    checkpoint = unlinked(runs_root, f"{entry.name}/context/checkpoint.json")
                    if checkpoint.is_file():
                        self.r_run_combo.addItem(entry.name, str(entry))
                except OSError:
                    continue
        except OSError as exc:
            self.r_preview_out.setPlainText(f"Could not read saved runs · {exc}")
            return
        if self.r_run_combo.count():
            self.r_run_combo.setCurrentIndex(max(0, self.r_run_combo.findData(previous)))
            self.btn_r_preview.setEnabled(True)
            self.r_preview_out.setPlaceholderText("Choose a saved run to check permissions, steps and remaining budget.")

    def _update_change_impact(self):
        self._invalidate_rerun()
        kind = self.r_change_kind.currentData()
        impact = RERUN.analyze_change_impact(kind)
        self.btn_r_edits.setVisible(kind == "prose_edit")
        self.btn_r_start.setVisible(kind in {"review_only", "rewrite"})
        self.lbl_r_impact.setText({
            "review_only": "Keep the saved text. Replace its assessment and request a fresh decision.",
            "rewrite": "Reuse sources and analysis. Archive the current draft before starting the writer.",
            "prose_edit": "Check claims and citations on the latest version in Reviewer. Search stays off.",
            "source_change": "Check claims, synthesis and references that used the previous source.",
            "measurement_change": "Confirm data again before recalculating tables, figures and conclusions.",
            "recipient_or_consent_change": "Review sharing in Materials before sending anything else.",
        }.get(kind, impact.uncertainty_notice))

    def _review_edited_draft(self):
        if not self.r_run_combo.currentData() or self._base is None:
            return
        relative = f"runs/{self.r_run_combo.currentText()}/08_report.md"
        try:
            unlinked(self._base, relative)
            REVIEWER.load_manuscript_and_sources(self._base, relative)
        except (OSError, ValueError) as exc:
            self.r_status.setText(str(exc))
            return
        self.w_ms_path.setText(relative)
        self._recheck()

    def _run_rerun_preview(self):
        self._invalidate_rerun()
        if not self.r_run_combo.currentData() or self._base is None:
            return
        kind = self.r_change_kind.currentData()
        impact = RERUN.analyze_change_impact(kind)
        recipient = self._recipient()
        node = impact.recommended_node or "reviewer"
        try:
            run = unlinked(self._base, f"runs/{self.r_run_combo.currentText()}")
            unlinked(run, "context/checkpoint.json")
            preview = RERUN.preview_selective_rerun(run, node, workspace_base=self._base, recipient=recipient)
            blockers = list(preview["blockers"])
            if kind not in {"review_only", "rewrite"}:
                blockers.append({
                    "prose_edit": "Open the latest version for a local check or a scoped AI review.",
                    "measurement_change": "Approve the updated data in Materials and start a new run.",
                    "source_change": "Start a new run with the replacement source and its sharing settings.",
                    "recipient_or_consent_change": "Sharing must be confirmed for the new recipient.",
                }.get(kind, impact.uncertainty_notice))
            if recipient != "openrouter":
                blockers.append("Choose the original OpenRouter recipient in Settings.")
            if not blockers:
                try:
                    from . import crew_state
                    record = crew_state.read_json(run, "context/checkpoint.json")
                    if ((record.get("options") or {}).get("run_experiments")
                            or (record.get("research_project") or {}).get("mode") == "new_experiment"):
                        raise ValueError("This older experiment is read-only. Use Experiment for isolated jobs.")
                    self._retry_plan = RERUN.prepare_retry(run, node, workspace_base=self._base)
                except (ValueError, OSError) as exc:
                    blockers.append(str(exc))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self.r_status.setText(f"Cannot verify the saved run · {exc}")
            return
        budget = preview["budget"]

        def amount(key):
            value = budget.get(key)
            return "unknown" if value is None else f"{value:,}"

        lines = []
        if blockers:
            lines.extend(["Before you continue", *[f"• {item}" for item in dict.fromkeys(blockers)], ""])
        if kind in {"review_only", "rewrite"}:
            lines.extend(["Keep    " + (", ".join(preview["retained_nodes"]) or "none"),
                          "Run     " + (" → ".join(preview["rerun_nodes"]) or "unavailable")])
        else:
            lines.extend(["Keep    " + (", ".join(impact.retained).replace("_", " ") or "none"),
                          "Check   " + ", ".join(impact.recheck).replace("_", " ")])
        plan = self._retry_plan
        if plan:
            subject = "Saved manuscript" if node == "reviewer" else "Saved writing brief"
            lines.extend(["", "OpenRouter  ·  verified free models",
                          f"{subject}  ·  question, evidence and analysis", *plan.materials])
            if plan.report_sha256:
                lines.append(f"Draft   {plan.report_sha256[:12]}  ·  08_report.md")
        lines.extend(["", "Run budget",
                      f"{amount('confirmed_http_attempts')} sent   ·   {amount('reserved_requests')} reserved"
                      f"   ·   {amount('remaining_requests')} requests left",
                      f"{amount('known_tokens')} known tokens   ·   {amount('held_tokens')} held"
                      f"   ·   {amount('remaining_tokens')} tokens left"])
        if budget.get("unknown_usage"):
            lines.append(f"Token usage unavailable for {amount('unknown_usage')} requests.")
        if budget.get("remaining_seconds") is not None:
            lines.append(f"Active time left   {int(budget['remaining_seconds'])} s")
        if plan:
            lines.extend(["", "Models", *plan.models])
        self.r_preview_out.setPlainText("\n".join(lines))
        self.r_status.setText("Review the scope before starting." if plan else "No request sent.")
        self.btn_r_start.setEnabled(bool(plan and not self.tasks.worker and not self.external_busy))

    def _request_rerun(self):
        plan = self._retry_plan
        if plan is None or self.tasks.worker or self.external_busy:
            return
        self._retry_plan = None
        self.btn_r_start.setEnabled(False)
        self.r_status.setText("Refresh the preview to request another run.")
        self.rerunRequested.emit(plan)
