"""R1: Qt Projects & Library panel backed by core.research_workspace.

Displays verified projects in the current workspace, project overview (next action,
linked runs, open issues, budget summary), content-fingerprinted source library
(distinguishing local storage from per-recipient sharing grants), and quarantined
read-only legacy/unverified runs. Switching workspaces clears filters and reloads.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from . import research_workspace as RW


class ResearchProjectsPanel(QWidget):
    """Compact R1 Projects & Library view integrated under Labs → More → Projects."""

    openMaterialsRequested = Signal(str)  # relative project path
    openRunRequested = Signal(str)        # absolute run directory
    resumeRunRequested = Signal(str)      # absolute run directory
    openSetupRequested = Signal()

    def __init__(self, *, recipient_fn=None, parent=None):
        super().__init__(parent)
        self._base: Path | None = None
        self._recipient_fn = recipient_fn
        self._index: dict | None = None
        self._selected_project_id: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        header = QHBoxLayout()
        self.lbl_title = QLabel("Projects & Library")
        self.lbl_title.setObjectName("crewhead")
        header.addWidget(self.lbl_title, 1)
        self.txt_filter = QLineEdit()
        self.txt_filter.setPlaceholderText("Filter projects or sources…")
        self.txt_filter.setClearButtonEnabled(True)
        self.txt_filter.textChanged.connect(self._render_project_list)
        header.addWidget(self.txt_filter, 1)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.clicked.connect(lambda: self.refresh(rebuild=False))
        header.addWidget(self.btn_refresh)
        self.btn_rebuild = QPushButton("Rebuild index")
        self.btn_rebuild.setToolTip("Rebuild the derived workspace index from canonical project and run files.")
        self.btn_rebuild.clicked.connect(lambda: self.refresh(rebuild=True))
        header.addWidget(self.btn_rebuild)
        root.addLayout(header)

        self.lbl_notice = QLabel("")
        self.lbl_notice.setObjectName("hint")
        self.lbl_notice.setWordWrap(True)
        self.lbl_notice.setTextFormat(Qt.PlainText)
        self.lbl_notice.setVisible(False)
        root.addWidget(self.lbl_notice)

        split = QSplitter(Qt.Horizontal)

        # Left column: verified projects + unlinked read-only runs
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)
        lv.addWidget(QLabel("Verified projects"))
        self.project_list = QListWidget()
        self.project_list.currentItemChanged.connect(self._on_project_selected)
        lv.addWidget(self.project_list, 2)
        self.lbl_unlinked = QLabel("Unlinked / read-only runs (0)")
        self.lbl_unlinked.setObjectName("hint")
        lv.addWidget(self.lbl_unlinked)
        self.unlinked_list = QListWidget()
        self.unlinked_list.itemDoubleClicked.connect(self._open_unlinked_item)
        lv.addWidget(self.unlinked_list, 1)
        split.addWidget(left)

        # Right column: project overview, next action, linked runs, source library
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(6)

        self.lbl_overview = QLabel("Select a project to inspect its overview, linked runs and source library.")
        self.lbl_overview.setWordWrap(True)
        self.lbl_overview.setTextFormat(Qt.PlainText)
        self.lbl_overview.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rv.addWidget(self.lbl_overview)

        actions = QHBoxLayout()
        self.btn_next_action = QPushButton("Open Setup")
        self.btn_next_action.setObjectName("primary")
        self.btn_next_action.clicked.connect(self._trigger_next_action)
        actions.addWidget(self.btn_next_action)
        self.btn_open_materials = QPushButton("Open in Materials")
        self.btn_open_materials.clicked.connect(self._open_selected_materials)
        actions.addWidget(self.btn_open_materials)
        self.btn_open_run = QPushButton("Open run")
        self.btn_open_run.clicked.connect(self._open_selected_run)
        actions.addWidget(self.btn_open_run)
        actions.addStretch(1)
        rv.addLayout(actions)

        rv.addWidget(QLabel("Linked runs"))
        self.runs_list = QListWidget()
        self.runs_list.currentItemChanged.connect(lambda *_: self._sync_buttons())
        self.runs_list.itemDoubleClicked.connect(lambda *_: self._open_selected_run())
        rv.addWidget(self.runs_list, 1)

        rv.addWidget(QLabel("Source library (local vs. granted for recipient)"))
        self.library_list = QListWidget()
        rv.addWidget(self.library_list, 1)

        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)
        self._sync_buttons()

    @property
    def base(self) -> Path | None:
        return self._base

    def _recipient(self) -> str:
        if callable(self._recipient_fn):
            try:
                return str(self._recipient_fn() or "")
            except Exception:  # noqa: BLE001
                return ""
        return ""

    def set_workspace(self, base: str | Path | None) -> None:
        new_base = Path(base).expanduser().resolve() if base else None
        if new_base != self._base:
            self._base = new_base
            self._selected_project_id = ""
            self.txt_filter.blockSignals(True)
            self.txt_filter.clear()
            self.txt_filter.blockSignals(False)
        self.refresh(rebuild=False)

    def refresh(self, *, rebuild: bool = False) -> None:
        if self._base is None or not self._base.is_dir():
            self._index = None
            self.project_list.clear()
            self.unlinked_list.clear()
            self.runs_list.clear()
            self.library_list.clear()
            self.lbl_unlinked.setText("Unlinked / read-only runs (0)")
            self.lbl_overview.setText("No workspace folder selected.")
            self.lbl_notice.setVisible(False)
            self._sync_buttons()
            return

        recipient = self._recipient()
        try:
            if rebuild:
                self._index = RW.rebuild_workspace_index(self._base, recipient=recipient, write_cache=True)
            else:
                self._index = RW.load_workspace_index(self._base, recipient=recipient)
        except Exception as exc:  # noqa: BLE001
            self._index = None
            self.lbl_notice.setText(f"Could not read workspace index: {exc}")
            self.lbl_notice.setVisible(True)
            self._sync_buttons()
            return

        notices = []
        dups = self._index.get("duplicate_project_ids") or []
        if dups:
            notices.append("Duplicate project IDs (auto-linking paused): " + ", ".join(dups))
        invalids = self._index.get("invalid_files") or []
        if invalids:
            notices.append(f"{len(invalids)} invalid project file(s) skipped.")
        if notices:
            self.lbl_notice.setText(" · ".join(notices))
            self.lbl_notice.setVisible(True)
        else:
            self.lbl_notice.setVisible(False)

        self._render_project_list()
        self._render_unlinked_list()

    def _render_project_list(self) -> None:
        self.project_list.clear()
        if not self._index:
            self._render_overview(None)
            return
        needle = self.txt_filter.text().strip().lower()
        projects = self._index.get("projects") or {}
        selected_row = -1
        for pid in sorted(projects):
            ov = projects[pid]
            proj = ov["project"]
            haystack = " ".join(
                [
                    pid,
                    proj.get("question", ""),
                    proj.get("mode", ""),
                    *(e.get("source_id", "") + " " + e.get("path", "") + " " + e.get("doi", "") for e in ov.get("library") or []),
                ]
            ).lower()
            if needle and needle not in haystack:
                continue
            runs_count = len(ov.get("linked_runs") or [])
            issues = ov.get("open_issues_count", 0)
            label = f"{pid}  [{proj.get('mode', '')}]  · {runs_count} run(s) · {issues} issue(s)"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, pid)
            self.project_list.addItem(item)
            if pid == self._selected_project_id:
                selected_row = self.project_list.count() - 1
        if self.project_list.count() > 0:
            self.project_list.setCurrentRow(selected_row if selected_row >= 0 else 0)
        else:
            self._render_overview(None)

    def _render_unlinked_list(self) -> None:
        self.unlinked_list.clear()
        rows = (self._index or {}).get("unlinked_read_only") or []
        self.lbl_unlinked.setText(f"Unlinked / read-only runs ({len(rows)})")
        for row in rows:
            item = QListWidgetItem(
                f"{row.get('run_id', '')} · {row.get('execution_status', '')} · read-only ({row.get('read_only_reason', '')})"
            )
            item.setData(Qt.UserRole, row)
            self.unlinked_list.addItem(item)

    def _on_project_selected(self, current, _previous) -> None:
        if current is None or not self._index:
            self._selected_project_id = ""
            self._render_overview(None)
            return
        pid = current.data(Qt.UserRole)
        self._selected_project_id = str(pid or "")
        ov = (self._index.get("projects") or {}).get(self._selected_project_id)
        self._render_overview(ov)

    def _render_overview(self, ov: dict | None) -> None:
        self.runs_list.clear()
        self.library_list.clear()
        if not ov:
            self.lbl_overview.setText("No verified project selected.")
            self._sync_buttons()
            return
        proj = ov["project"]
        budget = ov.get("budget_summary") or {}
        tokens = budget.get("actual_tokens")
        tok_label = f"{tokens:,} tokens" if isinstance(tokens, int) else "tokens unknown"
        if not budget.get("usage_complete", False):
            tok_label += " (partial)"
        reqs = budget.get("confirmed_http_attempts")
        req_label = f"{reqs} HTTP" if isinstance(reqs, int) else "HTTP unknown"
        action_labels = {
            "approve_gate": "Next: Approve pending gate",
            "resume_run": "Next: Resume saved run",
            "review_issues": "Next: Review open issues",
            "setup": "Next: Start in Setup",
        }
        next_key = ov.get("next_action", "setup")
        self.lbl_overview.setText(
            f"Project: {proj['project_id']} ({proj['relative_path']})\n"
            f"Question: {proj['question']}\n"
            f"Mode: {proj['mode']} · Open issues: {ov.get('open_issues_count', 0)} · Budget: {req_label}, {tok_label}\n"
            f"{action_labels.get(next_key, 'Next: Open Setup')}"
        )
        btn_text = {
            "approve_gate": "Review pending gate",
            "resume_run": "Resume run",
            "review_issues": "Open latest draft",
            "setup": "Open Setup",
        }
        self.btn_next_action.setText(btn_text.get(next_key, "Open Setup"))

        for run in ov.get("linked_runs") or []:
            gates = f" · gates: {', '.join(run['pending_gates'])}" if run.get("pending_gates") else ""
            match_tag = "" if run.get("project_matches_current", True) else " · project changed"
            item = QListWidgetItem(
                f"{run['run_id']} · {run['execution_status']} · {run['readiness_state']}{gates}{match_tag}"
            )
            item.setData(Qt.UserRole, run)
            self.runs_list.addItem(item)
        if self.runs_list.count() > 0:
            self.runs_list.setCurrentRow(0)

        for entry in ov.get("library") or []:
            versions = entry.get("versions") or []
            current_v = next((v for v in versions if v.get("is_current")), versions[0] if versions else None)
            grant_tag = "granted" if (current_v and current_v.get("granted_for_recipient")) else "local-only"
            recheck_tag = " · needs recheck" if entry.get("needs_recheck") else ""
            doi_tag = f" · DOI {entry['doi']}" if entry.get("doi") else ""
            item = QListWidgetItem(
                f"{entry['source_id']} [{entry['role']}] · {entry['path']} · {entry['status']} · {grant_tag} · {len(versions)} ver(s){recheck_tag}{doi_tag}"
            )
            item.setData(Qt.UserRole, entry)
            self.library_list.addItem(item)

        self._sync_buttons()

    def _current_overview(self) -> dict | None:
        if not self._index or not self._selected_project_id:
            return None
        return (self._index.get("projects") or {}).get(self._selected_project_id)

    def _sync_buttons(self) -> None:
        ov = self._current_overview()
        self.btn_open_materials.setEnabled(bool(ov))
        self.btn_next_action.setEnabled(bool(ov))
        self.btn_open_run.setEnabled(self.runs_list.currentItem() is not None)

    def _open_selected_materials(self) -> None:
        ov = self._current_overview()
        if ov:
            self.openMaterialsRequested.emit(ov["project"]["relative_path"])

    def _open_selected_run(self) -> None:
        item = self.runs_list.currentItem()
        if item is None or self._base is None:
            return
        run = item.data(Qt.UserRole)
        if isinstance(run, dict) and run.get("rel_dir"):
            self.openRunRequested.emit(str((self._base / run["rel_dir"]).resolve()))

    def _open_unlinked_item(self, item: QListWidgetItem) -> None:
        if self._base is None:
            return
        row = item.data(Qt.UserRole)
        if isinstance(row, dict) and row.get("rel_dir"):
            self.openRunRequested.emit(str((self._base / row["rel_dir"]).resolve()))

    def _trigger_next_action(self) -> None:
        ov = self._current_overview()
        if not ov or self._base is None:
            self.openSetupRequested.emit()
            return
        action = ov.get("next_action")
        target_id = ov.get("next_action_run_id")
        target_run = next((r for r in (ov.get("linked_runs") or []) if r.get("run_id") == target_id), None)
        if action in ("approve_gate", "resume_run") and target_run:
            self.resumeRunRequested.emit(str((self._base / target_run["rel_dir"]).resolve()))
        elif action == "review_issues" and target_run:
            self.openRunRequested.emit(str((self._base / target_run["rel_dir"]).resolve()))
        else:
            self.openSetupRequested.emit()
