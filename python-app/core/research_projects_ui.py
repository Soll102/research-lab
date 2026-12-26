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
    QComboBox,
    QDialog,
    QPlainTextEdit,
    QScrollArea,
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
from .labs_ui import StartPanel
from .research_project import unlinked
from .ui_design import configure_labs_tool_scroll


class ResearchProjectsPanel(QWidget):
    """Compact R1 Projects & Library view in the workspace sidebar."""

    openMaterialsRequested = Signal(str)  # relative project path
    openRunRequested = Signal(str)        # absolute run directory
    resumeRunRequested = Signal(str)      # absolute run directory
    openSetupRequested = Signal(str)
    reviewSourceRequested = Signal(str, str)

    def __init__(self, *, recipient_fn=None, parent=None):
        super().__init__(parent)
        self.setObjectName("projects")
        self._base: Path | None = None
        self._recipient_fn = recipient_fn
        self._index: dict | None = None
        self._selected_project_id: str = ""

        wrapper = QVBoxLayout(self)
        wrapper.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        wrapper.addWidget(scroll)
        body = QWidget()
        root = QVBoxLayout(body)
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
        self.btn_refresh.clicked.connect(lambda: self.refresh(rebuild=True))
        header.addWidget(self.btn_refresh)
        self.btn_refresh.setToolTip("Refresh projects, permissions and source versions from disk.")
        self.btn_manage = QPushButton("Research materials")
        self.btn_manage.clicked.connect(lambda: self.openMaterialsRequested.emit(""))
        header.addWidget(self.btn_manage)
        root.addLayout(header)

        self.lbl_notice = QLabel("")
        self.lbl_notice.setObjectName("hint")
        self.lbl_notice.setWordWrap(True)
        self.lbl_notice.setTextFormat(Qt.PlainText)
        self.lbl_notice.setVisible(False)
        root.addWidget(self.lbl_notice)

        self.empty = StartPanel("", "")
        self.btn_create = self.empty.add_button(
            "Create or open a project", "folder-open", self.btn_manage.click)
        self.btn_clear_filter = self.empty.add_button("Clear filter", "x", self.txt_filter.clear)
        root.addWidget(self.empty, 0, Qt.AlignTop)
        split = self.project_split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(14)

        # Left column: verified projects + unlinked read-only runs
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)
        lv.addWidget(QLabel("Verified projects"))
        self.project_list = QListWidget()
        self.project_list.currentItemChanged.connect(self._on_project_selected)
        self.project_list.itemDoubleClicked.connect(lambda *_: self._open_project())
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
        self.btn_next_action = QPushButton("Open project")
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

        library_bar = QHBoxLayout()
        library_bar.addWidget(QLabel("Source library"), 1)
        self.btn_inspect = QPushButton("Inspect source")
        self.btn_inspect.clicked.connect(self._inspect_source)
        library_bar.addWidget(self.btn_inspect)
        self.btn_review_source = QPushButton("Add to Reviewer")
        self.btn_review_source.clicked.connect(self._review_source)
        library_bar.addWidget(self.btn_review_source)
        rv.addLayout(library_bar)
        self.library_list = QListWidget()
        self.library_list.currentItemChanged.connect(lambda *_: self._sync_buttons())
        self.library_list.itemDoubleClicked.connect(self._inspect_source)
        rv.addWidget(self.library_list, 1)
        for view in (self.project_list, self.unlinked_list, self.runs_list, self.library_list):
            view.setWordWrap(True)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        split.addWidget(right)
        split.setSizes([270, 610])
        root.addWidget(split, 1)
        configure_labs_tool_scroll(scroll, body, "Projects and source library")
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
        self.refresh(rebuild=True)

    def _sync_empty_state(self):
        index = self._index or {}
        filtered = bool(self.txt_filter.text().strip() and index.get("projects"))
        empty = not self.project_list.count() and not index.get("unlinked_read_only")
        self.project_split.setVisible(not empty)
        self.empty.setVisible(empty)
        self.txt_filter.setVisible(bool(index.get("projects")))
        self.btn_manage.setVisible(not empty or filtered)
        self.btn_create.setVisible(not filtered)
        self.btn_clear_filter.setVisible(filtered)
        if filtered:
            self.empty.title.setText("No matching projects")
            self.empty.hint.setText("Try another project name, question or source, or clear the filter.")
        elif self._index is None and self._base and self._base.is_dir():
            self.empty.title.setText("Projects unavailable")
            self.empty.hint.setText("Check the workspace notice above, then use Refresh to try again.")
        else:
            self.empty.title.setText("Set up your first project")
            self.empty.hint.setText("Open Research materials to save a question, attach sources and review sharing. "
                                    "Saved projects and their runs will appear here.")

    def refresh(self, *, rebuild: bool = False) -> None:
        if self._base is None or not self._base.is_dir():
            self._index = None
            self.project_list.clear()
            self.unlinked_list.clear()
            self.runs_list.clear()
            self.library_list.clear()
            self.lbl_unlinked.setText("Unlinked / read-only runs (0)")
            self.lbl_overview.setText("Choose Research materials to start a project in your workspace.")
            self.lbl_notice.setVisible(False)
            self._sync_buttons()
            self._sync_empty_state()
            return

        recipient = self._recipient()
        try:
            if rebuild:
                self._index = RW.rebuild_workspace_index(self._base, recipient=recipient, write_cache=True)
            else:
                self._index = RW.load_workspace_index(self._base, recipient=recipient)
        except Exception as exc:  # noqa: BLE001
            self._index = None
            self.project_list.clear()
            self.unlinked_list.clear()
            self._render_overview(None)
            self.lbl_notice.setText(f"Could not read workspace index: {exc}")
            self.lbl_notice.setVisible(True)
            self._sync_buttons()
            self._sync_empty_state()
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
        previous = self._selected_project_id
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
            count = "1 run" if runs_count == 1 else f"{runs_count} runs"
            label = f"{pid}\n{count}   ·   {issues} open issues"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, pid)
            self.project_list.addItem(item)
            if pid == previous:
                selected_row = self.project_list.count() - 1
        if self.project_list.count() > 0:
            self.project_list.setCurrentRow(selected_row if selected_row >= 0 else 0)
        else:
            self._render_overview(None)

        self._sync_empty_state()

    def _render_unlinked_list(self) -> None:
        self.unlinked_list.clear()
        rows = (self._index or {}).get("unlinked_read_only") or []
        self.lbl_unlinked.setText(f"Unlinked / read-only runs ({len(rows)})")
        self.lbl_unlinked.setVisible(bool(rows))
        self.unlinked_list.setVisible(bool(rows))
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
            self.lbl_overview.setText("No matching projects." if self.txt_filter.text() else
                                      "Open Research materials to create a project or load a saved project file.")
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
        next_key = ov.get("next_action", "setup")
        mode = {"paper_from_existing_results": "Write from results",
                "literature_synthesis": "Research a topic"}.get(proj["mode"], "Experiment")
        draft = ov.get("draft") or {}
        version = ("Draft " + draft["version_id"] if draft.get("version_id") else
                   draft.get("error", "No local draft"))
        info = f"{mode}   ·   {version}   ·   {ov.get('open_issues_count', 0)} open issues"
        if ov.get("latest_run"):
            info += f"   ·   {req_label}, {tok_label}"
        self.lbl_overview.setText(f"{proj['question'][:240]}\n{info}")
        self.lbl_overview.setToolTip(proj["relative_path"])
        btn_text = {
            "approve_gate": "Review pending gate",
            "resume_run": "Resume run",
            "review_issues": "Open latest draft",
            "setup": "Open project",
        }
        self.btn_next_action.setText(btn_text.get(next_key, "Open project"))

        for run in ov.get("linked_runs") or []:
            gates = f" · gates: {', '.join(run['pending_gates'])}" if run.get("pending_gates") else ""
            match_tag = "" if run.get("project_matches_current", True) else " · project changed"
            item = QListWidgetItem(
                f"{run['run_id']}   ·   {run['execution_status'].replace('_',' ')}   ·   "
                f"{run['readiness_state'].replace('_',' ')}{gates}{match_tag}"
            )
            item.setData(Qt.UserRole, run)
            self.runs_list.addItem(item)
        if self.runs_list.count() > 0:
            self.runs_list.setCurrentRow(0)

        for entry in ov.get("library") or []:
            versions = entry.get("versions") or []
            current_v = next((v for v in versions if v.get("is_current")), None)
            grant_tag = "granted" if (current_v and current_v.get("granted_for_recipient")) else "local-only"
            recheck_tag = " · needs recheck" if entry.get("needs_recheck") else ""
            doi_tag = f" · DOI {entry['doi']}" if entry.get("doi") else ""
            version_label = "1 version" if len(versions) == 1 else f"{len(versions)} versions"
            item = QListWidgetItem(
                f"{entry['path']}   ·   {entry['role']}   ·   {grant_tag}   ·   {version_label}{recheck_tag}{doi_tag}"
            )
            related = []
            if entry.get("same_content"):
                related.append("Same file contents as " + ", ".join(entry["same_content"]))
            if entry.get("same_doi"):
                related.append("Same DOI, different content from " + ", ".join(entry["same_doi"]))
            if related:
                item.setText(item.text() + "\n" + " · ".join(related))
            item.setToolTip(f"{entry['source_id']} · {entry['status']} · {self._recipient() or 'No recipient'}")
            item.setData(Qt.UserRole, entry)
            self.library_list.addItem(item)

        if self.library_list.count():
            self.library_list.setCurrentRow(0)
        self._sync_buttons()

    def _current_overview(self) -> dict | None:
        if not self._index or not self._selected_project_id:
            return None
        return (self._index.get("projects") or {}).get(self._selected_project_id)

    def _sync_buttons(self) -> None:
        ov = self._current_overview()
        current = self.library_list.currentItem()
        entry = current.data(Qt.UserRole) if current else {}
        self.btn_inspect.setEnabled(bool(entry))
        self.btn_review_source.setEnabled(bool(entry.get("current_sha256") and entry["role"] != "figure"))
        self.btn_open_materials.setEnabled(bool(ov))
        self.btn_next_action.setEnabled(bool(ov))
        self.btn_open_run.setEnabled(bool(ov and self.runs_list.currentItem() is not None))

    def _review_source(self):
        item = self.library_list.currentItem()
        if not item:
            return
        entry = item.data(Qt.UserRole)
        try:
            data, _ = RW.read_library_version(self._base, self._index["workspace_id"], self._selected_project_id,
                                              entry["source_id"], entry["current_sha256"], current=True)
            data.decode("utf-8-sig")
        except (OSError, ValueError) as exc:
            self.lbl_notice.setText(str(exc))
            self.lbl_notice.show()
            return
        self.reviewSourceRequested.emit(entry["path"], entry["current_sha256"])

    def _inspect_source(self):
        item = self.library_list.currentItem()
        if not item:
            return
        entry = item.data(Qt.UserRole)
        project = self._selected_project_id
        base = self._base
        workspace = self._index["workspace_id"]
        dialog = QDialog(self)
        dialog.setWindowTitle(entry["path"])
        dialog.resize(660, 500)
        layout = QVBoxLayout(dialog)
        versions = QComboBox()
        versions.setAccessibleName("Source version")
        for version in entry["versions"]:
            label = "Current" if version["is_current"] else "Historical"
            if not version["stored_locally"]:
                label += " · unverified"
            versions.addItem(f"{label}   ·   {version['sha256'][:16]}", version)
        versions.setVisible(versions.count() > 0)
        layout.addWidget(versions)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setAccessibleName("Verified source and local notes")
        layout.addWidget(details)
        note = QLineEdit()
        note.setPlaceholderText("Local note for this version")
        add = QPushButton("Save note")
        layout.addWidget(note)
        layout.addWidget(add)

        def read(version):
            if self._base != base or self._selected_project_id != project:
                raise ValueError("Selection changed. Reopen the library.")
            return RW.read_library_version(base, workspace, project, entry["source_id"],
                                           version["sha256"], current=version["is_current"])

        def refresh():
            note.clear()
            add.setEnabled(False)
            note.setEnabled(False)
            version = versions.currentData()
            if not version:
                details.setPlainText("Source missing. Locate the file in Materials.")
                return
            recipients = ", ".join(version["granted_recipients"]) or "Local only"
            lines = [recipients]
            if version["doi"]:
                lines.append("DOI   ·   " + version["doi"])
            if version["seen_in_runs"]:
                lines.append("Runs   ·   " + ", ".join(version["seen_in_runs"]))
            lost = sorted(set(version["seen_in_runs"]) - set(version["verified_runs"]))
            if lost:
                lines.append("Unverified snapshots   ·   " + ", ".join(lost))
            if version["is_current"] and versions.count() > 1:
                lines.append(f"Historical versions   ·   {versions.count() - 1}")
            try:
                data, fmt = read(version)
                notes = RW.load_project_notes(base, project_id=project, version_sha256=version["sha256"])
                lines.extend("Note   ·   " + row["text"] for row in notes
                             if row.get("target_kind") == "source" and row.get("target_id") == entry["source_id"])
                if fmt in {"pdf", "png", "jpeg"}:
                    lines.extend(["", f"{fmt.upper()}   ·   {len(data):,} bytes"])
                else:
                    text = data.decode("utf-8-sig")
                    lines.extend(["", text[:4000] + ("…" if len(text) > 4000 else "")])
                add.setEnabled(bool(workspace))
                note.setEnabled(add.isEnabled())
            except (OSError, ValueError, RuntimeError) as exc:
                lines.append(str(exc))
            details.setPlainText("\n".join(lines))

        def save():
            version = versions.currentData()
            if not version or not note.text().strip():
                return
            try:
                read(version)
                RW.save_project_note(base, project_id=project, target_kind="source", target_id=entry["source_id"],
                                     version_sha256=version["sha256"], text=note.text(), expected_workspace_id=workspace)
            except (OSError, ValueError, RuntimeError) as exc:
                details.appendPlainText(str(exc))
                return
            refresh()

        versions.currentIndexChanged.connect(refresh)
        add.clicked.connect(save)
        note.returnPressed.connect(add.click)
        refresh()
        dialog.exec()
        dialog.deleteLater()

    def _open_project(self):
        ov = self._current_overview()
        if ov:
            self.openSetupRequested.emit(ov["project"]["relative_path"])

    def _open_selected_materials(self) -> None:
        ov = self._current_overview()
        if ov:
            self.openMaterialsRequested.emit(ov["project"]["relative_path"])

    def _open_run_record(self, row, *, resume=False):
        try:
            path = unlinked(self._base, row["rel_dir"])
            if not path.is_dir():
                raise ValueError("Run unavailable. Refresh the library.")
            if resume:
                linked, _ = RW.link_workspace_runs(self._base)
                if not any(run.run_id == row["run_id"] and run.rel_dir == row["rel_dir"]
                           and (run.resumable or run.pending_gates)
                           for run in linked.get(self._selected_project_id, ())):
                    raise ValueError("Run changed. Refresh the library before continuing.")
                self.resumeRunRequested.emit(str(path))
            else:
                self.openRunRequested.emit(str(path))
        except (OSError, ValueError, RuntimeError) as exc:
            self.lbl_notice.setText(str(exc))
            self.lbl_notice.show()

    def _open_selected_run(self) -> None:
        item = self.runs_list.currentItem()
        if item is None or self._base is None:
            return
        run = item.data(Qt.UserRole)
        if isinstance(run, dict) and run.get("rel_dir"):
            self._open_run_record(run)

    def _open_unlinked_item(self, item: QListWidgetItem) -> None:
        if self._base is None:
            return
        row = item.data(Qt.UserRole)
        if isinstance(row, dict) and row.get("rel_dir"):
            self._open_run_record(row)

    def _trigger_next_action(self) -> None:
        ov = self._current_overview()
        if not ov or self._base is None:
            self.openSetupRequested.emit("")
            return
        action = ov.get("next_action")
        target_id = ov.get("next_action_run_id")
        target_run = next((r for r in (ov.get("linked_runs") or []) if r.get("run_id") == target_id), None)
        if action in ("approve_gate", "resume_run") and target_run:
            eligible = [r for r in ov["linked_runs"] if r["pending_gates"] or r["resumable"]]
            if len(eligible) > 1:
                selected = self.runs_list.currentItem()
                chosen = selected.data(Qt.UserRole) if selected else {}
                if chosen not in eligible:
                    self.lbl_notice.setText("Select an unfinished run to continue.")
                    self.lbl_notice.show()
                    return
                target_run = chosen
            self._open_run_record(target_run, resume=True)
        elif action == "review_issues" and target_run:
            self._open_run_record(target_run)
        else:
            self.openSetupRequested.emit(ov["project"]["relative_path"])
