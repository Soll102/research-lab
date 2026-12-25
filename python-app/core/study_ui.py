"""One local notebook per saved project. Planning state is never a run permission."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QProgressBar,
    QPushButton, QRadioButton, QScrollArea, QSizePolicy, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import research_project as P, research_results as R, research_workspace as RW, workspace as WS
from .ui_design import configure_labs_tool_scroll
from .ui_icons import icon

STAGES = ("Idea", "Research plan", "Experiment", "Analysis", "Writing", "Review & Export")
FIELDS = ("hypothesis", "method", "metrics", "notes", "interpretation")
ROUTES = (
    ("Test an idea", "Plan a study, run an experiment and interpret the results.", 1),
    ("Review literature", "Collect sources and go straight from research to writing.", 0),
    ("Use existing results", "Add measurements and inspect the observations.", 1),
    ("Review a manuscript", "Open a local draft in Reviewer without a model.", None),
)


def label(text, style="guideStep"):
    widget = QLabel()
    widget.setTextFormat(Qt.PlainText)
    widget.setText(text)
    widget.setWordWrap(True)
    widget.setObjectName(style)
    return widget


def button(text, callback, symbol="", primary=False):
    widget = QPushButton(text)
    widget.setMinimumHeight(34)
    widget.setObjectName("primary" if primary else "resumeLink")
    if symbol:
        widget.setIcon(icon(symbol, "accent_ink" if primary else "accent"))
    widget.clicked.connect(lambda _=False: callback())
    return widget


def card(layout, title):
    frame = QFrame()
    frame.setObjectName("card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(16, 14, 16, 14)
    box.setSpacing(9)
    box.addWidget(label(title, "deskHeading"))
    layout.addWidget(frame)
    return box


def actions(layout, *buttons):
    row = QHBoxLayout()
    for item in buttons:
        row.addWidget(item)
    row.addStretch()
    layout.addLayout(row)


def create_project(base, project_id, question, route):
    mode = ROUTES[route][2]
    if mode is None:
        raise ValueError("Choose a study type.")
    project = P.validate_project(dict(schema=1, project_id=project_id.strip(),
        question=question.strip(), mode=P.MODES[mode], materials=[]))
    relative = f"research/{project['project_id']}.json"
    with WS.metadata_update(base):
        path = P.unlinked(base, relative)
        if path.exists() or any(p.project_id == project["project_id"] for p in RW.discover_projects(base).projects):
            raise ValueError("This project ID already exists. Choose another ID or open Projects.")
        WS.atomic_write(path, P.canonical(project), base=base)
    return relative


class NewStudy(QDialog):
    def __init__(self, win, question="", route=0, *, chosen=False):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("New research")
        self.resize(510, 348 if chosen else 490)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(label(ROUTES[route][0] if chosen else "Where are you starting?", "studyTitle"))
        self.routes = QButtonGroup(self)
        for i, (title, hint, _) in enumerate(ROUTES):
            option = QRadioButton(title)
            option.setObjectName("studyRoute")
            option.setToolTip(hint)
            option.setVisible(not chosen)
            self.routes.addButton(option, i)
            layout.addWidget(option)
        self.hint = label("", "hint")
        layout.addWidget(self.hint)
        self.form = QWidget()
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. response-time")
        self.name.setAccessibleName("Project ID")
        self.question = QPlainTextEdit()
        self.question.setPlainText(question)
        self.question.setAccessibleName("Research question")
        self.question.setPlaceholderText("What do you want to find out?")
        self.question.setMaximumHeight(84)
        form.addWidget(label("Project ID  ·  lowercase letters, numbers and hyphens", "hint"))
        form.addWidget(self.name)
        form.addWidget(label("Research question", "menuName"))
        form.addWidget(self.question)
        form.addWidget(label("Only the question and project details are saved locally. Add files separately.", "hint"))
        layout.addWidget(self.form)
        layout.addStretch()
        self.error = label("", "labsSetupError")
        self.error.hide()
        layout.addWidget(self.error)
        self.create = button("Create project", self._create, "plus", True)
        actions(layout, self.create, button("Cancel", self.reject))
        self.routes.idClicked.connect(self._route)
        self.routes.button(route).setChecked(True)
        self._route(route)
        self.name.setFocus()

    def _route(self, index):
        self.form.setVisible(index != 3)
        self.hint.setText(ROUTES[index][1])
        self.create.setText("Open Reviewer" if index == 3 else "Create project")
        self.error.hide()

    def _create(self):
        route = self.routes.checkedId()
        if route == 3:
            self.accept()
            self.win._open_labs_studio_tab(0)
            return
        try:
            if self.win._workspace_busy():
                raise ValueError("Wait for the current run before switching projects.")
            base = WS.ensure_layout()
            if base != self.win.workspace_panel.base:
                self.win.workspace_panel.reload()
            self.win.labs_presenter.check_workspace(base)
            if not self.name.text().strip():
                self.name.setFocus()
                raise ValueError("Enter a project ID such as response-time.")
            rel = create_project(base, self.name.text(), self.question.toPlainText(), route)
            self.win.workspace_panel.research_panel.load_project(rel)
        except (ValueError, OSError, RuntimeError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()
        self.win.study.go(3 if route == 2 else 1)


class Notebook:
    """Per-project append history and working notes, separate from scientific inputs."""

    def __init__(self, base, relative, project):
        self.base = Path(base)
        self.key = P.sha([relative, project["project_id"]])
        self.relative = f".labs-notes/{self.key}.json"
        self.outline = f"notes/drafts/{project['project_id']}-{self.key[:8]}.md"
        self.snapshot = self._read()
        self.state = json.loads(self.snapshot) if self.snapshot else {}
        if (not isinstance(self.state, dict) or self.state.get("schema", 1) != 1
                or any(not isinstance(self.state.get(k, ""), str) for k in FIELDS)
                or not isinstance(self.state.get("events", []), list)
                or not all(isinstance(v, str) for v in self.state.get("events", []))
                or type(self.state.get("stage", 0)) is not int or self.state.get("stage", 0) not in range(6)):
            raise ValueError("Invalid local notebook. The original was left intact.")
        self.state["schema"] = 1
        self.state.setdefault("events", [])

    def _read(self):
        path = P.unlinked(self.base, self.relative)
        return P.read_bytes(path) if path.exists() else None

    def save(self, fields, event, stage):
        updated = {**self.state, **fields, "stage": stage}
        if updated == self.state and not event:
            return
        if event:
            stamp = datetime.now().strftime("%Y-%m-%d  %H:%M")
            updated["events"] = [f"{stamp}    {event}", *updated["events"][:149]]
        data = P.canonical(updated)
        if len(data) > WS.MAX_READ_BYTES:
            raise ValueError("Notebook too large. Shorten the notes before saving.")
        with WS.metadata_update(self.base):
            if self._read() != self.snapshot:
                raise ValueError("Notebook changed on disk. Copy your edits before reopening the project.")
            WS.atomic_write(P.unlinked(self.base, self.relative), data, base=self.base)
        self.state, self.snapshot = updated, data


def grouped_trials(rows):
    """Don't put unlike metrics, units or populations on the same scale."""
    groups = {}
    for row in rows:
        key = tuple(row.get(k) for k in ("experiment_id", "dataset", "split", "metric", "unit", "aggregation"))
        groups.setdefault(key, []).append(row)
    return groups


class StudyHome(QScrollArea):
    """The entry surface offers the four ways in, without any project-only controls."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 18, 20, 24)
        layout.setSpacing(12)
        layout.addWidget(label("Start a research project", "homeTitle"))
        layout.addWidget(label("Choose what you already have. You can return to your work at any time.", "introHint"))
        layout.addSpacing(6)
        routes = QGridLayout()
        routes.setSpacing(12)
        self.routes = []
        for i, ((title, hint, _), symbol) in enumerate(zip(ROUTES, ("flask-conical", "book-open", "chart-no-axes-combined", "check"))):
            tile = QPushButton()
            tile.setObjectName("entryTile")
            tile.setAccessibleName(title)
            tile.setAccessibleDescription(hint)
            tile.setMinimumHeight(116)
            tile.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row = QHBoxLayout(tile)
            row.setContentsMargins(16, 12, 18, 12)
            row.setSpacing(14)
            mark = QLabel()
            mark.setObjectName("entryMark")
            mark.setPixmap(icon(symbol, "accent").pixmap(QSize(23, 23), self.devicePixelRatioF()))
            row.addWidget(mark, 0, Qt.AlignVCenter)
            text = QVBoxLayout()
            text.setAlignment(Qt.AlignVCenter)
            text.setSpacing(4)
            text.addWidget(label(title, "deskHeading"))
            text.addWidget(label(hint, "introHint"))
            row.addLayout(text, 1)
            for child in tile.findChildren(QLabel):
                child.setAttribute(Qt.WA_TransparentForMouseEvents)
            tile.clicked.connect(lambda _=False, index=i: self.start(index))
            routes.addWidget(tile, i // 2, i % 2)
            self.routes.append(tile)
        layout.addLayout(routes)
        layout.addSpacing(8)
        bar = QHBoxLayout()
        bar.addWidget(label("Your projects", "deskHeading"), 1)
        bar.addWidget(button("View all", lambda: win._open_labs_destination("projects")))
        layout.addLayout(bar)
        self.listing = QVBoxLayout()
        layout.addLayout(self.listing)
        self.info = label("", "hint")
        layout.addWidget(self.info)
        layout.addStretch()
        quick = card(layout, "Other ways to work")
        actions(quick, button("Quick AI run", lambda: win._show_labs_tool(win.labs_setup_scroll), "play"),
                button("Open draft", lambda: win._open_labs_studio_tab(1), "pencil"),
                button("Quick guide   F1", win._show_labs_guide, "book-open"))
        configure_labs_tool_scroll(self, body, "Home")

    def start(self, route):
        if route == 3:
            self.win._open_labs_studio_tab(0)
        else:
            self.win.study.new(route, chosen=True)

    def refresh(self):
        while self.listing.count():
            widget = self.listing.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.info.setText("Your saved projects will appear here.")
        base = self.win.workspace_panel.base
        if not base or not base.is_dir():
            return
        try:
            discovery = RW.discover_projects(base)
            records = [r for r in discovery.projects if r.project_id not in discovery.duplicate_project_ids]
            records.sort(key=lambda r: P.unlinked(base, r.relative_path).stat().st_mtime_ns, reverse=True)
            for r in records[:4]:
                name = " ".join(r.question.split())
                name = (name[:64] + "…") if len(name) > 64 else name
                link = button((r.project_id[:24] + "     /     " + name).replace("&", "&&"),
                              lambda path=r.relative_path: self.open_project(path), "folder-open")
                link.setToolTip(r.question)
                link.setObjectName("projectLink")
                link.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                self.listing.addWidget(link)
            if records:
                self.info.setText("")
            if discovery.duplicate_project_ids or discovery.invalid_files:
                self.info.setText("Some projects need attention. Open View all to see workspace notices.")
        except (OSError, ValueError, RuntimeError) as exc:
            self.info.setText(str(exc))

    def open_project(self, path):
        try:
            if self.win._workspace_busy():
                raise ValueError("Finish the current run before switching projects.")
            panel = self.win.workspace_panel.research_panel
            if panel.relative != path or not panel.use_project.isChecked() or P.load_project(panel.base, path) != panel.project:
                panel.load_project(path)
            if panel.project["mode"] == "new_experiment":
                self.win._show_labs_tool(panel)
            else:
                self.win.study.go(-1)
        except (OSError, ValueError, RuntimeError) as exc:
            self.info.setText(str(exc))


class StudyDesk(QScrollArea):
    """Project overview, editable research plan, experiment history and observation plots."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.panel = win.workspace_panel.research_panel
        self.book = None
        self.stage = -1
        self.runs = []
        self.fields = {}
        self.dirty = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(650)
        self.timer.timeout.connect(self.flush)
        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(4, 6, 10, 8)
        root.setSpacing(12)
        header = QHBoxLayout()
        self.question = label("", "studyTitle")
        header.addWidget(self.question, 1)
        self.save_state = label("", "hint")
        header.addWidget(self.save_state)
        self.save_button = button("Save notes", self.flush, "save")
        header.addWidget(self.save_button)
        root.addLayout(header)
        self.notice = label("", "labsSetupError")
        self.notice.hide()
        root.addWidget(self.notice)
        self.pages = {}
        for stage, build in ((-1, self._overview), (0, self._idea), (1, self._plan), (2, self._experiment), (3, self._analysis)):
            page = QWidget()
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(12)
            build(box)
            self.pages[stage] = page
            page.hide()
            root.addWidget(page)
        root.addStretch()
        configure_labs_tool_scroll(self, body, "Project workspace")

    def _idea(self, box):
        brief = card(box, "Study brief")
        self.brief = label("")
        brief.addWidget(self.brief)
        actions(brief, button("Edit project details", lambda: self.materials(0), "pencil"),
                button("Project overview", lambda: self.go(-1), "folder-open"))
        work = card(box, "AI-assisted research")
        work.addWidget(label("You can work locally through the steps on the left. To run the AI workflow, "
                             "review your materials, permissions and limits first.", "hint"))
        actions(work, button("Configure AI run", lambda: self.win._show_labs_tool(self.win.labs_setup_scroll), "play"),
                button("Review sharing", lambda: self.materials(3), "settings-2"))

    def _overview(self, box):
        self.metrics = []
        row = QHBoxLayout()
        for name in ("Materials", "Runs", "Observations", "Open issues"):
            cell = card(row, name)
            value = label("", "studyTitle")
            cell.addWidget(value)
            self.metrics.append(value)
        box.addLayout(row)
        route = card(box, "Your next step")
        self.recommendation = label("")
        route.addWidget(self.recommendation)
        self.resume = button("Continue", self._continue, "play", True)
        actions(route, self.resume, button("Research plan", lambda: self.go(1), "pencil"),
                button("Projects && Library", self.library, "folder-open"))
        self.budget = label("", "hint")
        route.addWidget(self.budget)
        journal = card(box, "Activity  ·  saved on this device")
        self.events = QListWidget()
        self.events.setAccessibleName("Project activity")
        self.events.setFixedHeight(118)
        journal.addWidget(self.events)

    def _field(self, layout, key, title, example, height=68):
        layout.addWidget(label(title, "menuName"))
        field = QPlainTextEdit()
        field.setAccessibleName(title)
        field.setPlaceholderText(example)
        field.setFixedHeight(height)
        field.setObjectName("deskEdit")
        field.textChanged.connect(self._edited)
        self.fields[key] = field
        layout.addWidget(field)

    def _plan(self, box):
        columns = QHBoxLayout()
        columns.setSpacing(16)
        main, side = QVBoxLayout(), QVBoxLayout()
        columns.addLayout(main, 3)
        columns.addLayout(side, 2)
        box.addLayout(columns)
        plan = card(main, "Define your approach")
        self._field(plan, "hypothesis", "Objective or hypothesis", "What would support or contradict your idea?", 89)
        self._field(plan, "method", "Method", "Define your sources, comparison groups and procedure.", 119)
        self._field(plan, "metrics", "Measures and criteria", "What would answer the question? Include units.", 85)
        main.addStretch()
        sources = card(side, "Reading list")
        self.source_summary = label("", "hint")
        sources.addWidget(self.source_summary)
        for text, cb, symbol in (
                ("Add sources", lambda: self.materials(1), "plus"),
                ("Project library", self.library, "book-open"),
                ("Find papers", lambda: self.win._set_page("papers"), "search"),
                ("Read a PDF", self.read_pdf, "folder-open")):
            link = button(text, cb, symbol)
            link.setObjectName("projectLink")
            sources.addWidget(link)
        notes = card(side, "Notes")
        self._field(notes, "notes", "Included in the first local draft", "Record the citation, page and claim.", 92)
        side.addStretch()

    def _experiment(self, box):
        tools = card(box, "Experiment workspace")
        self.protocol = label("")
        tools.addWidget(self.protocol)
        actions(tools, button("Experiment tools", self.win._labs_show_experiments, "flask-conical", True),
                button("Add results", lambda: self.materials(1), "plus"),
                button("Saved runs", self.open_runs, "refresh-cw"))
        tools.addWidget(label("Choose a script or a fixed batch in Experiment tools. Review the inputs before running. "
                              "Attach the resulting measurements in Materials to analyse them.", "hint"))
        history = card(box, "Linked study runs")
        self.history = QTreeWidget()
        self.history.setHeaderLabels(["Run", "Execution", "Review", "Requests", "Tokens"])
        self.history.setRootIsDecorated(False)
        self.history.setMinimumHeight(155)
        self.history.setAccessibleName("Compare linked runs")
        self.history.header().setSectionResizeMode(QHeaderView.Stretch)
        self.history.itemDoubleClicked.connect(lambda *_: self._open_run())
        history.addWidget(self.history)
        self.open_run = button("Open selected run", self._open_run)
        actions(history, self.open_run, button("Refresh", lambda: self.go(2), "refresh-cw"))
        history.addWidget(label("An asterisk indicates partial usage. A completed run still needs manuscript review.", "hint"))

    def _analysis(self, box):
        data = card(box, "Observations")
        self.summary = label("")
        data.addWidget(self.summary)
        actions(data, button("Add or validate data", lambda: self.materials(1), "plus"),
                button("Review observations", lambda: self.materials(2), "check"),
                button("Sharing", lambda: self.materials(3), "settings-2"))
        self.groups = QComboBox()
        self.groups.setAccessibleName("Metric, unit and observation group")
        self.groups.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.groups.currentIndexChanged.connect(self._plot)
        data.addWidget(self.groups)
        self.table = QTreeWidget()
        self.table.setAccessibleName("Measurements and relative magnitude")
        self.table.setHeaderLabels(["Method / run", "Value", "Magnitude", "Trial", "Approval"])
        self.table.setRootIsDecorated(False)
        self.table.header().setSectionResizeMode(QHeaderView.Stretch)
        self.table.currentItemChanged.connect(self._detail)
        self.table.setMinimumHeight(150)
        data.addWidget(self.table)
        self.detail = label("", "hint")
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        data.addWidget(self.detail)
        notes = card(box, "Interpretation")
        self.transfer_table = button("Add approved table to notes", self._add_table, "plus")
        notes.addWidget(self.transfer_table)
        self._field(notes, "interpretation", "Findings and limitations",
                    "What do these observations show? Record failures, uncertainty and confounders.", 86)

    @property
    def linked(self):
        return bool(self.panel.project and self.panel.use_project.isChecked()
                    and self.panel.base == self.win.workspace_panel.base)

    @property
    def literature(self):
        return self.linked and self.panel.project["mode"] == P.MODES[0]

    def new(self, route=0, *, copy_question=False, chosen=False):
        if self.win._workspace_busy():
            self.win.statusBar().showMessage("Finish or stop the active run before creating a project.", 6000)
            return
        question = self.win.txt_question.toPlainText() if copy_question and not self.linked else ""
        dialog = NewStudy(self.win, question, route, chosen=chosen)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def install_navigation(self, layout):
        self.footer = QFrame()
        self.footer.setObjectName("studyFooter")
        row = QHBoxLayout(self.footer)
        row.setContentsMargins(8, 5, 8, 5)
        self.previous = button("Back", lambda: self.go(self.back_stage))
        self.aid = button("Assistant", self.assistant, "message-square")
        self.forward = button("Next", lambda: self.go(self.next_stage), primary=True)
        self.guidance = label("", "hint")
        self.guidance.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.previous)
        row.addWidget(self.guidance, 1)
        row.addWidget(self.aid)
        row.addWidget(self.forward)
        layout.addWidget(self.footer)
        self.footer.hide()
        self.win.labs_studio_panel.tabs.tabBar().hide()
        self.win.labs_studio_panel.lbl_ws.hide()

    def project_changed(self, *_):
        self.flush()
        # A hidden page must not expose another project's notes after a workspace switch.
        if self.win.labs_tools.currentWidget() is self:
            self.win._show_labs_tool(self.win.labs_setup_scroll)
        self.win._sync_studio_shortcuts()

    def sync_navigation(self):
        win = self.win
        page = win.labs_tools.currentWidget()
        in_tools = win.labs_work_area.currentWidget() is win.labs_tools_host
        self.active_key = None
        stage = None
        title = win.lbl_labs_tool_page.text()
        project = self.panel.project["project_id"] if self.linked else ""
        if not in_tools:
            title = ("Run progress", "Run report", "Run artifacts", "Draft checks")[win.crew_tabs.currentIndex()]
        elif page is win.study_home:
            self.active_key = "home"
            title = "Home"
        elif page is win.labs_projects_panel:
            self.active_key = "projects"
            title = "Projects & Library"
        elif page is win.labs_runs_page:
            self.active_key = "runs"
            title = "Saved runs"
        elif page is self:
            stage = self.stage
            title = STAGES[stage] if stage >= 0 else "Overview"
        elif page is self.panel:
            stage = 3 if self.panel.steps.currentIndex() >= 2 else (0 if self.panel.steps.currentIndex() == 0 else 1)
            if self.panel.steps.currentIndex() == 1 and self.stage in (2, 3):
                stage = self.stage
            title = "Data & permissions"
        elif page is win.labs_setup_scroll:
            title = "Configure AI run"
            if self.linked:
                stage = 0
        elif page is win.labs_studio_panel:
            index = page.tabs.currentIndex()
            stage = {0: 5, 1: 4}.get(index)
            title = ("Review & Export", "Writing", "Rerun preview", "Agent pilot")[index]
        elif page is win.labs_utility_stack and win.labs_utility_stack.currentWidget() is win.labs_utility_pages["experiments"][0]:
            stage = 2
            title = "Experiment tools"
        if page is win.labs_studio_panel and stage in (4, 5) and self.linked:
            studio = win.labs_studio_panel
            field = studio.rev_ms_path if stage == 5 else studio.w_ms_path
            if (not self.book or self.book.base != self.panel.base or
                    self.book.key != P.sha([self.panel.relative, project]) or field.text().strip() != self.book.outline):
                stage = None
        if stage is not None and self.linked:
            self.active_key = ("idea", "research", "experiment", "analysis", "writer", "reviewer")[stage] if stage >= 0 else "overview"
            title = f"{project[:24]}    /    {title}"
        win.study_path.setText(title)
        win.study_path.setToolTip(title)
        visible = self.linked and stage is not None and in_tools
        self.footer.setVisible(visible)
        if not visible:
            return
        self.view_stage = stage
        self.back_stage = 1 if stage == 4 and self.literature else max(-1, stage - 1)
        self.next_stage = 4 if stage == 1 and self.literature else (stage + 1 if stage < 5 else -1)
        if page is self.panel:
            self.next_stage = stage
        if page is win.labs_setup_scroll:
            self.next_stage = -1
        self.previous.setVisible(stage > 0 and page is not self.panel)
        self.forward.setVisible(stage != -1)
        prefix = "Return to " if page is self.panel else "Next · "
        self.forward.setText((prefix + STAGES[self.next_stage].replace("&", "&&")) if self.next_stage >= 0 else "Overview")
        hints = ("Review the question and plan your study.", "Add sources and define your method.",
                 "Attach the measurements to your project.", "Check results. Writing creates a local outline.",
                 "Compare, accept and recheck your edits.", "Export your selected draft from Writing.")
        hint = "Choose a step or continue below." if stage == -1 else hints[stage]
        if page is self.panel:
            hint = "Save your changes before returning to the project."
        elif stage == 3 and getattr(self, "has_outline", False):
            hint = "Writing will reopen the existing draft. New notes stay separate."
        elif stage == 1 and self.literature:
            hint = "Literature review skips experiments. Writing opens your local draft."
        if page is win.labs_studio_panel:
            hint = "Export the checked draft or save findings separately." if stage == 5 else "Save your edit before checking the latest version."
        if page is win.labs_setup_scroll:
            hint = "Starting an AI run requires a separate confirmation."
        self.guidance.setText(hint)

    def assistant(self):
        from PySide6.QtWidgets import QCheckBox
        prompts = ("Clarify this question and identify the main assumptions.",
                   "Propose a method, evidence criteria and limitations.",
                   "Suggest controls, repeat trials and measurements.",
                   "What checks would distinguish signal from noise? Do not invent data.",
                   "Suggest an outline separating observations from interpretations.",
                   "Suggest review checks for claims, citations and uncertainty.")
        dialog = QDialog(self.win)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle("Project assistant")
        dialog.resize(510, 350)
        box = QVBoxLayout(dialog)
        box.addWidget(label("Prepare a question for AI Chat", "deskHeading"))
        box.addWidget(label("Edit the message first. No files or notes are attached. You decide when to send in AI Chat.", "hint"))
        field = QPlainTextEdit()
        field.setAccessibleName("Message preview")
        field.setPlainText(prompts[max(0, self.view_stage)])
        box.addWidget(field)
        include = QCheckBox("Include project question")
        box.addWidget(include)
        question = self.panel.project["question"]
        shown = QPlainTextEdit()
        shown.setPlainText(question)
        shown.setReadOnly(True)
        shown.setMaximumHeight(96)
        shown.hide()
        include.toggled.connect(shown.setVisible)
        box.addWidget(shown)

        def transfer():
            message = field.toPlainText().strip()
            if not message:
                return
            if include.isChecked():
                message += "\n\n" + question
            dialog.accept()
            self.win._set_page("ai")
            chat = self.win.txt_chat
            original = chat.toPlainText()
            chat.setPlainText(original + ("\n\n" if original else "") + message)
            chat.setFocus()
        actions(box, button("Open in AI Chat", transfer, "message-square", True), button("Cancel", dialog.reject))
        dialog.open()


    def _edited(self):
        self.dirty = True
        self.save_state.setText("Unsaved changes")
        self.timer.start()

    def _error(self, exc):
        self.notice.setText(str(exc))
        self.notice.show()
        self.win.statusBar().showMessage(str(exc), 10000)

    def flush(self, event=""):
        self.timer.stop()
        if not self.book or not (self.dirty or event):
            return True
        fields = {k: widget.toPlainText() for k, widget in self.fields.items()}
        try:
            stage = self.stage if self.stage >= 0 else self.book.state.get("stage", 0)
            self.book.save(fields, event or ("Analysis notes saved" if stage == 3 else "Research plan updated"), stage)
        except (OSError, ValueError, RuntimeError) as exc:
            self._error(exc)
            self.save_state.setText("Not saved")
            return False
        self.dirty = False
        self.save_state.setText("Saved locally")
        self.notice.hide()
        return True

    def _bind(self):
        panel = self.panel
        if not self.linked:
            raise ValueError("Open a saved project before continuing.")
        if P.load_project(panel.base, panel.relative) != panel.project:
            raise ValueError("This project changed on disk. Reload it in Materials.")
        key = P.sha([panel.relative, panel.project["project_id"]])
        if self.book and self.book.base == panel.base and self.book.key == key:
            return
        self.book = Notebook(panel.base, panel.relative, panel.project)
        for k, field in self.fields.items():
            field.blockSignals(True)
            field.setPlainText(self.book.state.get(k, ""))
            field.blockSignals(False)
        self.save_state.setText("Local notebook")
        self.runs.clear()

    def go(self, stage):
        """Only navigate. Starting a model, running code or approving data is always explicit."""
        win = self.win
        if getattr(win, "_active_page", None) != "crew":
            win._set_page("crew")
        if not self.flush():
            return
        if stage == 0 and not self.linked:
            self.new(0, copy_question=True)
            return
        if not self.linked:
            if stage == -1:
                win._show_labs_tool(win.labs_projects_panel)
            elif stage in (4, 5):
                win._open_labs_studio_tab(5 - stage)
            else:
                self.new(2 if stage == 3 else 0, copy_question=True)
            return
        self.notice.hide()
        try:
            self._bind()
            self.stage = stage
            self.has_outline = P.unlinked(self.book.base, self.book.outline).exists()
            if stage in (4, 5):
                self._manuscript(stage)
                return
            self.question.setText(self.panel.project["question"][:220])
            self.question.setToolTip(self.panel.project["question"])
            for key, page in self.pages.items():
                page.setVisible(key == stage)
            self.save_button.setVisible(stage in (1, 3))
            self.save_state.setVisible(stage in (1, 3))
            if stage in (-1, 2):
                self._read_runs()
            if stage == 1:
                count = len(self.panel.project["materials"])
                self.source_summary.setText(("1 material in this project" if count == 1 else f"{count} materials in this project")
                                            if count else "Add your first source or search for papers.")
            if stage == 0:
                self.brief.setText("Literature review  ·  Gather and compare published evidence, then write your synthesis."
                                   if self.literature else "Empirical study  ·  Define a method, collect observations and report results.")
            if stage == -1:
                self._overview_data()
            elif stage == 2:
                self._run_data()
            elif stage == 3:
                self._observations()
            win._show_labs_tool(self)
            self.verticalScrollBar().setValue(0)
            if stage >= 0 and self.book.state.get("stage") != stage:
                self.flush("Opened " + STAGES[stage])
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            if self.win.labs_tools.currentWidget() is self:
                self.win._show_labs_tool(self.win.labs_setup_scroll)
                self.win.labs_setup.show_error(str(exc))
            self._error(exc)

    def _read_runs(self):
        self.runs = []
        index = RW.rebuild_workspace_index(self.book.base, recipient=self.win._labs_recipient(), write_cache=False)
        ov = index["projects"].get(self.panel.project["project_id"])
        if not ov or ov["project"]["relative_path"] != self.panel.relative:
            raise ValueError("Could not match a unique project. Check the project IDs in Projects.")
        self.runs = ov["linked_runs"]
        self.issues = ov["open_issues_count"]

    def _overview_data(self):
        values = (len(self.panel.project["materials"]), len(self.runs),
                  len(self.panel.registry["observations"]) if self.panel.registry else "—", self.issues)
        for metric, value in zip(self.metrics, values):
            metric.setText(str(value))
        self.events.clear()
        self.events.addItems(self.book.state["events"] or ["No saved notes yet. Start with the research plan."])
        run = next((r for r in self.runs if r["project_matches_current"]), None)
        self.budget.setText("No run for these inputs yet. Limits are set in Setup.")
        if run:
            usage = "partial" if not run["usage_complete"] else "recorded"
            self.budget.setText(f"Latest run  ·  {run['run_id']}  ·  {run['confirmed_http_attempts']} requests"
                                f"  ·  {run['actual_tokens'] if run['actual_tokens'] is not None else 'unknown'} tokens ({usage})")
        if run and (run["pending_gates"] or run["resumable"]):
            action = ("View saved runs", "A run needs attention. Review its status before continuing.", self.open_runs)
        elif run and run["has_report"]:
            action = ("Open report", "Inspect the latest run report and check its evidence before exporting.",
                      lambda: self.win._labs_open_run_path(str(P.unlinked(self.book.base, run["rel_dir"]))))
        elif P.unlinked(self.book.base, self.book.outline).is_file():
            action = ("Continue writing", "Your local manuscript is ready to reopen. Check edits before export.", lambda: self.go(4))
        elif not self.fields["method"].toPlainText().strip():
            action = ("Plan research", "Describe the method and what would count as evidence.", lambda: self.go(1))
        elif not self.literature and not self.panel.registry:
            action = ("Prepare results", "Run an experiment or attach results, then validate the materials.", lambda: self.go(2))
        elif not self.literature and not self._approved():
            action = ("Analyse results", "Inspect the observations before choosing which to approve.", lambda: self.go(3))
        else:
            action = ("Start writing", "Create a local outline or use Setup for an AI-assisted draft.", lambda: self.go(4))
        self.resume.setText(action[0])
        self.recommendation.setText(action[1])
        self.next_action = action[2]

    def _continue(self):
        self.next_action()

    def _run_data(self):
        self.protocol.setText(self.fields["method"].toPlainText()[:400] or "Write a method in Research before experimenting.")
        self.history.clear()
        for run in self.runs:
            text = run["run_id"] + ("" if run["project_matches_current"] else " · earlier inputs")
            token = run["actual_tokens"]
            item = QTreeWidgetItem([text, run["execution_status"], run["readiness_state"],
                str(run["confirmed_http_attempts"]), ("—" if token is None else str(token)) + ("" if run["usage_complete"] else "*")])
            item.setData(0, Qt.UserRole, run["rel_dir"])
            self.history.addTopLevelItem(item)
        self.open_run.setEnabled(bool(self.runs))
        if self.runs:
            self.history.setCurrentItem(self.history.topLevelItem(0))
        else:
            self.history.addTopLevelItem(QTreeWidgetItem(["No linked runs yet"]))

    def _open_run(self):
        item = self.history.currentItem()
        if item and item.data(0, Qt.UserRole):
            try:
                self.win._labs_open_run_path(str(P.unlinked(self.book.base, item.data(0, Qt.UserRole))))
            except OSError as exc:
                self._error(exc)

    def _approved(self):
        if self.panel.registry and self.panel.inventory:
            from .crew_research import _optional
            try:
                approval = _optional(self.panel.base, "research_approval.json")
                R.verify_approval(self.panel.registry, approval, self.panel.inventory["sha256"])
                return set(approval["selected_ids"])
            except (OSError, ValueError, TypeError, KeyError):
                pass
        return set()

    def _observations(self):
        registry = self.panel.registry or {}
        rows = registry.get("observations", [])
        self.approved = self._approved()
        self.transfer_table.setVisible(bool(self.approved))
        self.groups.blockSignals(True)
        self.groups.clear()
        for key, group in grouped_trials(rows).items():
            self.groups.addItem("   /   ".join(str(x or "—") for x in key), group)
        self.groups.blockSignals(False)
        self.table.setVisible(bool(rows))
        self.groups.setVisible(bool(rows))
        self.detail.setVisible(bool(rows))
        if not rows:
            self.summary.setText("No observations in this snapshot. Check Materials and validate the measurement files.")
        else:
            failed = sum(r["trial_status"] != "succeeded" for r in rows)
            self.summary.setText(f"Validated snapshot  ·  {len(rows)} observations  ·  {failed} failed or excluded"
                                 f"  ·  {len(self.approved)} approved  ·  {len(registry.get('issues', []))} findings")
        self._plot()

    def _add_table(self):
        from .crew_research import _optional
        try:
            approval = _optional(self.panel.base, "research_approval.json")
            R.verify_approval(self.panel.registry, approval, self.panel.inventory["sha256"])
            for item in self.panel.inventory["materials"]:
                if P.sha(P.read_bytes(P.unlinked(self.panel.base, item["path"]))) != item["sha256"]:
                    raise ValueError("Data changed. Validate and approve the new inputs before copying.")
            table = R.render_observations(self.panel.registry, approval["selected_ids"])
            field = self.fields["interpretation"]
            if table not in field.toPlainText():
                field.appendPlainText(table)
                self.flush("Copied approved observations to local notes")
            field.setFocus()
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._error(exc)

    def _plot(self):
        self.table.clear()
        rows = self.groups.currentData() or []
        magnitudes = [abs(Decimal(r["value"])) for r in rows if r["trial_status"] == "succeeded"]
        peak = max(magnitudes, default=0)
        for row in rows:
            val = row.get("value")
            item = QTreeWidgetItem([row["method"] + " / " + row["run_id"], str(val if val is not None else "—"),
                    "", row["trial_status"], "Approved" if row["id"] in self.approved else "Not approved"])
            item.setData(0, Qt.UserRole, row)
            self.table.addTopLevelItem(item)
            if row["trial_status"] == "succeeded":
                bar = QProgressBar()
                bar.setObjectName("magnitude")
                bar.setTextVisible(False)
                bar.setRange(0, 1000)
                bar.setValue(int(abs(Decimal(val)) / peak * 1000) if peak else 0)
                bar.setToolTip("Absolute value relative to the largest magnitude in this group")
                self.table.setItemWidget(item, 2, bar)
        if rows:
            self.table.setCurrentItem(self.table.topLevelItem(0))

    def _detail(self, item):
        if item:
            row = item.data(0, Qt.UserRole)
            source = row["binding"]
            location = " / ".join(f"{k.replace('_', ' ')} {v}" for k, v in source["location"].items())
            self.detail.setText(f"{row['id']}  ·  {source['material_id']}  ·  {location[:160]}  ·  "
                                + (row.get("reason") or "Bar length shows absolute magnitude, not significance."))

    def materials(self, index):
        self.flush()
        if index == 1:
            self.panel.import_role.setCurrentIndex(1 if self.stage == 1 else 0)
        self.panel.steps.setCurrentIndex(index)
        self.win._show_labs_tool(self.panel)

    def library(self):
        panel = self.win.labs_projects_panel
        panel.txt_filter.clear()
        panel._selected_project_id = self.panel.project["project_id"]
        self.win._show_labs_tool(panel)

    def open_runs(self):
        self.win._requested_study_filter = "project:" + self.panel.project["project_id"]
        self.win._show_labs_tool(self.win.labs_runs_page)

    def _manuscript(self, stage):
        from .manuscript_reviewer import load_manuscript_and_sources
        studio = self.win.labs_studio_panel
        base, relative = self.book.base, self.book.outline
        path = P.unlinked(base, relative)
        if not path.exists():
            if stage == 5:
                self.win._open_labs_studio_tab(0)
                studio.rev_ms_path.clear()
                studio.rev_sources_path.clear()
                studio.rev_status.setText("Choose the manuscript and evidence to check, or create a project draft in Writing.")
                return
            parts = ["# " + self.panel.project["question"]]
            for title, key in (("Introduction", "hypothesis"), ("Related work", "notes"), ("Methods", "method"),
                               ("Evaluation criteria", "metrics"), ("Discussion", "interpretation")):
                parts.append("## " + title + "\n\n" + (self.fields[key].toPlainText().strip() or "…"))
            parts.append("## Conclusion\n\n…")
            with WS.metadata_update(base):
                if not path.exists():
                    WS.atomic_write(path, ("\n\n".join(parts) + "\n").encode("utf8"), base=base)
            self.has_outline = True
            self.flush("Created local outline from planning notes")
        text, _, _ = load_manuscript_and_sources(base, relative)
        self.win._show_labs_tool(studio)
        if stage == 4:
            studio.open_report_history(relative, text)
        else:
            studio.tabs.setCurrentIndex(0)
            if studio.rev_ms_path.text() != relative:
                studio.rev_sources_path.clear()
            studio.rev_ms_path.setText(relative)
            studio.rev_version.setCurrentIndex(0)
            studio.rev_filter.setCurrentIndex(0)
            studio._run_local_review()
        self.win._sync_studio_shortcuts()
        if stage != 4 or studio.w_ms_path.text() == relative:
            self.flush("Opened " + STAGES[stage])

    def read_pdf(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Read a local paper", str(self.book.base), "PDF (*.pdf)")
        if not path:
            return
        try:
            from PySide6.QtPdf import QPdfDocument
            from PySide6.QtPdfWidgets import QPdfView
        except ImportError:
            self._error("The Qt PDF reader is unavailable on this installation.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(Path(path).name)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.resize(820, 680)
        layout = QVBoxLayout(dialog)
        doc = QPdfDocument(dialog)
        if doc.load(path) != QPdfDocument.Error.None_:
            self._error("Could not open this PDF. Check that it is readable and unlocked.")
            dialog.deleteLater()
            return
        view = QPdfView(dialog)
        view.setDocument(doc)
        view.setPageMode(QPdfView.PageMode.MultiPage)
        view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        layout.addWidget(view)
        field = QLineEdit()
        field.setPlaceholderText("Note about the current page")
        layout.addWidget(field)

        def annotate():
            if field.text().strip():
                page = view.pageNavigator().currentPage() + 1
                self.fields["notes"].appendPlainText(f"{Path(path).name}, p. {page} — {field.text().strip()}")
                field.clear()
                self.flush("Saved a PDF page note")
        actions(layout, button("Add to literature notes", annotate, "plus", True), button("Close", dialog.accept))
        dialog.open()
