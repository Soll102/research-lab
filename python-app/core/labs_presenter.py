"""In-memory ownership of the visible Labs question, context and limits."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSignalBlocker

from .labs_ui import WORKFLOWS


@dataclass(frozen=True)
class _Selection:
    base: Path | None
    workflow: str
    project_file: str = ""


@dataclass
class _Draft:
    question: str = ""
    files: tuple[str, ...] = ()
    chat: str = ""
    seeds: tuple[dict, ...] = ()
    label: str = ""


class LabsPresenter:
    """Switch the whole draft at once. Only limits survive a project reload."""

    def __init__(self, window):
        self.window = window
        self.setup = window.labs_setup
        self.files = window.workspace_panel
        self.materials = self.files.research_panel
        self._drafts: dict[_Selection, _Draft] = {}
        self._limits: dict[_Selection, tuple[int, int]] = {}
        self._selected = _Selection(self.files.base, self.setup.workflow())
        self._linked = False
        self.setup.workflowChanged.connect(self._switch_workflow)
        self.materials.projectChanged.connect(self._project_loaded)
        self.materials.use_project.toggled.connect(self._toggle_project)
        self.files.baseChanging.connect(self._remember)
        self.files.baseChanged.connect(self._changed_workspace)
        self.files.inputsChanged.connect(self._show_files)
        self._display(self._selected)

    def _remember(self):
        win = self.window
        self._limits[self._selected] = (self.setup.words.currentData(), self.setup.requests.value())
        if not self._selected.project_file:
            self._drafts[self._selected] = _Draft(
                self.setup.question.toPlainText(), tuple(self.files.inputs),
                win._crew_pending_ctx, tuple(deepcopy(win._crew_pending_seeds)), win.lbl_crew_ctx.text(),
            )

    def _display(self, selection):
        self._selected = selection
        win = self.window
        project = self.materials.project if selection.project_file else None
        writing = selection.workflow == WORKFLOWS[1]
        win.btn_crew_run.setText("Start writing" if writing else "Start research")
        self.setup.show_error()
        self.setup.show_project(project["project_id"] if project else "")
        if selection in self._limits:
            words, requests = self._limits[selection]
            self.setup.words.setCurrentIndex(self.setup.words.findData(words))
            self.setup.requests.setValue(requests)
        draft = self._drafts.pop(selection, _Draft())
        self.setup.question.setPlainText(project["question"] if project else draft.question)
        win._crew_pending_ctx = draft.chat
        win._crew_pending_seeds = list(draft.seeds)
        win.lbl_crew_ctx.setText(draft.label)
        win.crew_ctx_row.setVisible(bool(draft.chat or draft.seeds))
        self.files.set_inputs_allowed(not project and not writing)
        self.files.set_inputs(draft.files)

    def _show_files(self, paths):
        self.setup.show_files(paths if self.files.allow_inputs else [])

    def _changed_workspace(self, base):
        self._linked = False
        self._display(_Selection(base, self.setup.workflow()))

    def _switch_workflow(self, workflow):
        self._remember()
        project = self.materials.project
        linked = bool(self._linked and project and project["mode"] == workflow)
        with QSignalBlocker(self.materials.use_project):
            self.materials.use_project.setChecked(linked)
        self._display(_Selection(self.files.base, workflow, self.materials.relative if linked else ""))

    def _project_loaded(self, record):
        mode = record["mode"]
        if mode not in WORKFLOWS:
            self._linked = False
            self._switch_workflow(self.setup.workflow())
            self.setup.show_error("This saved experiment is available in Materials only.")
            return
        self._linked = True
        if self.setup.workflow() == mode:
            self._switch_workflow(mode)
        else:
            self.setup.radios[mode].setChecked(True)

    def _toggle_project(self, checked):
        project = self.materials.project
        if checked and project:
            self._project_loaded(project)
        elif not checked:
            self._linked = False
            self._switch_workflow(self.setup.workflow())

    def select_topic(self):
        """A chat handoff always goes to this workspace's unlinked topic."""
        self._linked = False
        if self.setup.workflow() != WORKFLOWS[0]:
            self.setup.radios[WORKFLOWS[0]].setChecked(True)
        elif self.materials.use_project.isChecked():
            self.materials.use_project.setChecked(False)

    def check_workspace(self, base):
        if base != self._selected.base or base != self.files.base or base != self.materials.base:
            raise ValueError("Workspace changed. Reopen Workspace files and review this draft before starting.")

    def project_options(self, question):
        options = self.materials.start_options()
        if not options:
            if self.setup.workflow() == WORKFLOWS[1]:
                raise ValueError("Select “Use this project” in Materials to write from saved results.")
            if self._selected.project_file:
                raise ValueError("Project selection changed. Reopen the project in Materials.")
            return {}
        if (options["research_mode"] != self.setup.workflow()
                or options["project_file"] != self._selected.project_file):
            raise ValueError("Check the selected workflow and saved project in Materials.")
        if question != options["question"]:
            raise ValueError("The displayed question differs from the saved project. Save or reload it in Materials.")
        return options
