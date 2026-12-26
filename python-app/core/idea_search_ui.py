"""Review search scope, observe the worker and stage selected project references."""
from __future__ import annotations

from threading import Event

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from . import idea_search as search, research_project as P
from .ui_icons import icon


def _label(text, style="hint"):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(style)
    label.setWordWrap(True)
    label.setText(text)
    return label


class PaperSearchDialog(QDialog):
    progress = Signal(str)

    def __init__(self, desk):
        super().__init__(desk.win)
        self.desk = desk
        panel = desk.panel
        self.job = search.ProjectSearch(panel.base, panel.relative, panel.project)
        self.saved = self.job.load()
        self.running = self.closing = False
        self.cancel = Event()
        self.setWindowTitle(f"Find papers · {panel.project['project_id']}")
        self.resize(830, min(590, self.screen().availableGeometry().height() - 60))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)
        scope = QHBoxLayout()
        scope.addWidget(_label("Search queries", "deskHeading"), 1)
        self.providers = {}
        for name in search.PROVIDERS:
            box = QCheckBox(name)
            box.setChecked(not self.saved or name in self.saved["providers"])
            self.providers[name] = box
            scope.addWidget(box)
        layout.addLayout(scope)
        layout.addWidget(_label("Only the queries below go to the selected indexes. Queries and results are saved in this workspace."))
        self.queries = QPlainTextEdit()
        self.queries.setAccessibleName("Search queries, one per line")
        self.queries.setPlaceholderText("One query per line, up to three")
        self.queries.setFixedHeight(90)
        lines = self.saved["queries"] if self.saved else search.suggest_queries(panel.project["question"])
        self.queries.setPlainText("\n".join(lines))
        layout.addWidget(self.queries)

        tools = QHBoxLayout()
        self.start = QPushButton()
        self.start.setObjectName("primary")
        self.start.setIcon(icon("search", "accent_ink"))
        self.stop = QPushButton("Stop")
        self.stop.setObjectName("danger")
        self.limit = _label("")
        tools.addWidget(self.start)
        tools.addWidget(self.stop)
        tools.addWidget(self.limit, 1)
        self.log = QPushButton("Search log")
        self.log.setCheckable(True)
        tools.addWidget(self.log)
        layout.addLayout(tools)
        self.status = _label("", "menuName")
        layout.addWidget(self.status)
        self.results = QTreeWidget()
        self.results.setObjectName("studyGrid")
        self.results.setAccessibleName("Papers ranked by query overlap")
        self.results.setHeaderLabels(["Paper", "Year", "Index", "Available"])
        self.results.setRootIsDecorated(False)
        self.results.setSelectionMode(QAbstractItemView.SingleSelection)
        self.results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.results.header().setStretchLastSection(False)
        self.results.header().setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1, 68), (2, 110), (3, 135)):
            self.results.setColumnWidth(col, width)
        layout.addWidget(self.results, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFixedHeight(94)
        self.details.setAccessibleName("Publication details and search log")
        self.details.setPlaceholderText("Select a paper to read the available abstract and citation details.")
        layout.addWidget(self.details)
        footer = QHBoxLayout()
        self.open_paper = QPushButton("Open paper")
        self.open_paper.setEnabled(False)
        self.add = QPushButton("Add to Materials")
        self.add.setIcon(icon("plus"))
        self.close_button = QPushButton("Close")
        footer.addWidget(_label("Review and save checked papers as one reference file in Materials."), 1)
        footer.addWidget(self.open_paper)
        footer.addWidget(self.add)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)
        for button in (self.start, self.stop, self.open_paper, self.add, self.close_button, self.log):
            button.setAutoDefault(False)
            button.setMinimumHeight(34)
        self.close_button.clicked.connect(self.reject)
        self.open_paper.clicked.connect(self._open_paper)
        self.add.clicked.connect(self._stage)
        self.queries.textChanged.connect(self._controls)
        for box in self.providers.values():
            box.toggled.connect(self._controls)
        self.start.clicked.connect(self._run)
        self.stop.clicked.connect(self.request_stop)
        self.log.toggled.connect(self._details)
        self.progress.connect(self.status.setText)
        self.results.itemChanged.connect(self._selection)
        self.results.currentItemChanged.connect(self._details)
        panel.use_project.toggled.connect(self._link_changed)
        self._render()
        self._controls()

    def _plan(self):
        return search.plan(self.queries.toPlainText().splitlines(),
                           [name for name, box in self.providers.items() if box.isChecked()])

    def _matches(self, approved):
        return (self.saved and list(approved.queries) == self.saved["queries"]
                and list(approved.providers) == self.saved["providers"])

    def _resume(self, approved):
        return self._matches(approved) and self.saved["status"] in ("stopped", "running")

    def _controls(self):
        self.stop.setEnabled(self.running and not self.cancel.is_set())
        self.queries.setReadOnly(self.running)
        for box in self.providers.values():
            box.setEnabled(not self.running)
        self.start.setEnabled(False)
        self.log.setEnabled(bool(self.saved) and not self.running)
        self.results.setEnabled(False)
        self.add.setEnabled(False)
        self.open_paper.setEnabled(False)
        try:
            approved = self._plan()
        except ValueError as exc:
            self.limit.setText(str(exc))
            return
        resume = self._resume(approved)
        if self.saved and self._matches(approved) and not self.running:
            self.results.setEnabled(True)
            self._selection()
            self._details()
        used = len(self.saved["steps"]) if resume else 0
        self.limit.setText(f"Up to {len(approved.tasks) - used} requests · {search.MAX_PAPERS} papers"
                           f" · {search.MAX_SECONDS} s total · No model calls")
        self.start.setText("Resume remaining" if resume else
                           ("New search…" if self.saved else "Approve && search"))
        self.start.setEnabled(not self.running)

    def _current(self):
        panel = self.desk.panel
        return (self.desk.linked and panel.base == self.job.base and panel.relative == self.job.relative
                and P.sha(panel.project) == self.job.project_hash)

    def _link_changed(self, linked):
        if not linked:
            self.reject()

    def _run(self):
        if self.running or not self._current():
            return
        approved = self._plan()
        fresh = bool(self.saved and not self._resume(approved))
        if fresh and QMessageBox.question(self, "Start a new search?",
                "Send the displayed queries to the selected indexes and replace this search history? "
                "Previously imported files will be kept.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
            return
        self.cancel.clear()
        self.running = True
        self.log.setChecked(False)
        self.results.clear()
        self.details.clear()
        self.status.setText("Preparing search…")
        self._controls()
        self.desk.win._run(self.job.run, self._received, approved, modal=False,
                           on_error=self._error, on_finished=self._finished, fresh=fresh,
                           stopped=self.cancel.is_set, progress=self.progress.emit)

    def request_stop(self):
        self.cancel.set()
        self.stop.setEnabled(False)
        self.status.setText("Stopping after the current request…")

    def reject(self):
        if self.running:
            self.closing = True
            self.request_stop()
            return
        super().reject()

    def _error(self, message):
        self.status.setText("Search stopped. Reopen the project to check the last saved step.")
        self.details.setPlainText(message)
        self.saved = None
        self.closing = not self._current()

    def _received(self, state):
        if self.closing or not self._current():
            self.closing = True
            return
        self.saved = state
        self._render()

    def _finished(self):
        self.running = False
        if self.closing:
            self.reject()
        else:
            self._controls()

    def _render(self):
        if not self.saved:
            self.status.setText("Review the queries, then approve the search. Results will appear here.")
            return
        steps = self.saved["steps"]
        papers = self.saved["papers"]
        failed = sum(s["status"] != "ok" for s in steps)
        outcome = {"complete": "Search complete", "stopped": "Stopped", "running": "Interrupted",
                   "partial": "Partial results", "failed": "Search failed", "time_limit": "Time limit reached"}
        summary = f"{outcome[self.saved['status']]} · {len(steps)} steps · {len(papers)} matches"
        if failed:
            summary += f" · {failed} failed or unconfirmed"
        elif not papers:
            summary += " · Try fewer keywords."
        self.status.setText(summary)
        for paper in papers:
            item = QTreeWidgetItem([paper["title"], paper.get("published", "")[:4] or "—",
                                    paper["source"], "Abstract" if paper.get("abstract") else "Metadata only"])
            item.setCheckState(0, Qt.Unchecked)
            self.results.addTopLevelItem(item)
        if papers:
            self.results.setCurrentItem(self.results.topLevelItem(0))
        else:
            self.log.setChecked(True)

    def _details(self, *_):
        self.open_paper.setEnabled(False)
        if self.log.isChecked() and self.saved:
            self.details.setPlainText("\n".join(
                f"{i}. {s['provider']} · {s['status']} · {s['query']}" for i, s in enumerate(self.saved["steps"], 1)))
            return
        index = self.results.indexOfTopLevelItem(self.results.currentItem())
        if index < 0:
            self.details.clear()
            return
        paper = self.saved["papers"][index]
        self.open_paper.setToolTip(paper["url"])
        self.open_paper.setEnabled(self.results.isEnabled())
        self.details.setPlainText("\n".join(filter(None, [
            paper["title"], ", ".join(paper["authors"]), paper["url"],
            paper.get("abstract") or "No abstract provided. Bibliographic details only."])))

    def _open_paper(self):
        index = self.results.indexOfTopLevelItem(self.results.currentItem())
        if index >= 0 and self._current():
            url = self.saved["papers"][index]["url"]
            if not QDesktopServices.openUrl(QUrl(url)):
                self.status.setText("Could not open the paper. Copy its link from the details below.")

    def _checked(self):
        return [self.saved["papers"][i] for i in range(self.results.topLevelItemCount())
                if self.results.topLevelItem(i).checkState(0) == Qt.Checked]

    def _selection(self, *_):
        self.add.setEnabled(self.results.isEnabled() and not self.running and bool(self._checked()))

    def _stage(self):
        if self.running or not self._current():
            return
        panel = self.desk.panel
        try:
            if panel.materials.rowCount() >= 8:
                raise ValueError("This project already has eight materials. Free a slot before importing.")
            if panel.project_path.text() != panel.relative or panel._editor_project() != panel.project:
                raise ValueError("Save pending changes in Materials before adding references.")
            path = self.job.reference_file(self._checked())
            relative = path.relative_to(panel.base).as_posix()
            if any(m["path"] == relative for m in panel.project["materials"]):
                raise ValueError("This selection is already in Materials.")
            panel.import_file(path, "reference")
        except (ValueError, OSError, RuntimeError) as exc:
            self.status.setText(str(exc))
            return
        self.accept()
        self.desk.materials(1)
