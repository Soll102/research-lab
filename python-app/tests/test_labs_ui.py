"""Offline Labs UI regression tests: python python-app/tests/test_labs_ui.py.

Only the Labs page is built. The local review integration test uses a real
worker with synthetic data. No real credentials, network or user workspace.
"""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["NEWSREPORTS_NO_AUTO_MODEL_REFRESH"] = "1"
_TEMP = tempfile.TemporaryDirectory(prefix="labs-ui-tests-")
_ROOT = Path(_TEMP.name)
# Budget initializes at import; redirect its store before importing core.
os.environ["LOCALAPPDATA"] = str(_ROOT / "local")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_real_read_text = Path.read_text


def _read_without_secrets(path, *args, **kwargs):
    if path.name == ".env":
        raise PermissionError("Offline UI tests do not read .env")
    return _real_read_text(path, *args, **kwargs)


_secret_guard = patch.object(Path, "read_text", _read_without_secrets)
_network_guard = patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden"))
_secret_guard.start()
from core import config, storage, ui_design, ui_main, workspace, crew_protocol as PROTOCOL
_secret_guard.stop()
from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QPushButton, QScrollArea,
    QStackedWidget, QWidget,
)

APP = QApplication.instance() or QApplication([])
ui_design.configure_typography(APP)
APP.setStyleSheet(ui_design.theme_stylesheet(True))
ui_main._ensure_pdf_fonts(APP)


class QuietHUD(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Reserve the same space as the existing chart without rendering one.
        self.setMinimumHeight(235)

    def set_active(self, on):
        self.active = on


class FakeCrewWorker(QObject):
    step = Signal(object)
    gate = Signal(object)
    done = Signal(object)
    finished = Signal()
    instances = []

    def __init__(self, question, key, stop_flag, **kwargs):
        super().__init__()
        self.question = question
        self.key = key
        self.stop_flag = stop_flag
        self.options = kwargs
        self.running = False
        self.instances.append(self)

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

    def decide(self, value, *, gate_id=None):
        self.last_gate_id = gate_id
        self.decision = value


class LabsWindow(ui_main.MainWindow):
    def _confirm_send_preview(self, summary, *, title="Confirm data to send"):
        # Offscreen harness: no blocking modal dialog; tests opt into explicit
        # preview assertions by patching this method.
        return True

    def __init__(self, benchmark_tools=None):
        self.benchmark_tools = benchmark_tools
        # Deliberately bypass MainWindow startup (feeds, model refresh, settings).
        QMainWindow.__init__(self)
        self._workers = []
        self.nav = {}
        root = QWidget()
        self.setCentralWidget(root)
        row = QHBoxLayout(root)
        self.sidebar = QWidget()
        self.sidebar.setFixedWidth(160)
        row.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        row.addWidget(self.stack, 1)
        self.pages = {}
        self.pages["crew"] = self._build_crew_page()
        self.pages["news"] = QWidget()
        for page in self.pages.values():
            self.stack.addWidget(page)
        self._set_page("crew")
        self.resize(1500, 800)
        self.show()
        APP.processEvents()

    def showEvent(self, event):
        # No DWM/native window manipulation in an offscreen test.
        QMainWindow.showEvent(self, event)


class LabsUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=_ROOT)
        self.base = Path(self.temp.name)
        # A temporary settings file alone does not isolate the OS keyring.
        from types import SimpleNamespace
        secrets = {}
        backend = SimpleNamespace(get=lambda name: secrets.get(name, ""),
                                  set=secrets.__setitem__, delete=lambda name: secrets.pop(name, None))
        self.patches = [
            patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden")),
            patch.object(Path, "read_text", _read_without_secrets),
            patch.object(storage, "_db_path", return_value=self.base / "store.json"),
            patch.object(storage, "_CREDENTIAL_BACKEND", backend),
            patch.object(config, "storage_dir", return_value=self.base / "workspace"),
            patch.object(workspace, "legacy_runs_dir", return_value=self.base / "legacy"),
            patch.object(ui_main, "TokenHUD", QuietHUD),
            patch.object(ui_main, "CrewWorker", FakeCrewWorker),
            patch.object(ui_main.budget, "FREE_MODELS", dict(ui_main.budget._BUNDLED_FREE_MODELS)),
            patch.object(ui_main.budget, "ROLE_MODELS", {role: list(models)
                         for role, models in ui_main.budget._DEFAULT_ROLE_MODELS.items()}),
            patch.object(ui_main.MainWindow, "_refresh_quota"),
            patch.object(ui_main.budget.BUDGET, "snapshot", return_value={
                "calls": 0, "cap": 1000, "crew_remaining": 950, "chat_reserve": 50}),
            patch.object(ui_main.budget.BUDGET, "remaining", return_value=950),
        ]
        for p in self.patches:
            p.start()
        storage.set_setting("openrouter_key", "offline-test-key")
        FakeCrewWorker.instances.clear()
        self.windows = []

    def tearDown(self):
        from PySide6.QtCore import QEvent
        for window in self.windows:
            window.close()
            window.deleteLater()
            # processEvents alone leaves hidden windows alive for later theme tests.
            APP.sendPostedEvents(window, QEvent.DeferredDelete)
        APP.processEvents()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def window(self, *, development=False):
        tools = None
        if development:
            from benchmarks.desktop import BenchmarkTools
            tools = BenchmarkTools()
        window = LabsWindow(tools)
        self.windows.append(window)
        return window

    def test_setup_uses_english_labels_for_both_workflows(self):
        win = self.window()
        setup = win.labs_setup
        research, from_results = setup.radios.values()
        self.assertEqual(research.text(), "Research a topic")
        self.assertEqual(from_results.text(), "Write from results")
        self.assertEqual(setup.attach.text(), "Attach files")
        self.assertEqual(win.btn_crew_run.text(), "Start research")
        from_results.click()
        self.assertEqual(win.btn_crew_run.text(), "Start writing")
        self.assertEqual(setup.materials.text(), "Review materials")
        setup.limits_toggle.click()
        self.assertEqual(setup.words.currentText(), "3,000 words")

    def test_setup_and_revised_report_open_the_local_reviewer(self):
        win = self.window()
        win.labs_setup.review_existing.click()
        studio = win.labs_studio_panel
        self.assertIs(win.labs_tools.currentWidget(), studio)
        base = win.workspace_panel.base
        folder = base / "runs" / "studio"
        folder.mkdir(parents=True)
        (folder / "08_report.md").write_text("The original was 18 s [1].")
        (folder / "08_report_polished.md").write_text("The revision was 18 ms [1].")
        win._crew_run_dir = str(folder)
        win._load_labs_report_versions(preferred="revised")
        win._render_crew_report()
        win.btn_studio_report.click()
        self.assertEqual(studio.rev_ms_path.text(), "runs/studio/08_report_polished.md")
        self.assertIn("18 ms", studio.rev_inspector.toPlainText())
        self.assertIn("Evidence not checked", studio.rev_status.text())
        self.assertTrue(win.empty_report.isHidden())
        (base / "notes.md").write_text("The revision was 18 ms.")
        studio.rev_sources_path.setText("notes.md")
        win.btn_studio_report.click()
        self.assertEqual(studio.rev_sources_path.text(), "notes.md")
        win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData("original"))
        win.btn_studio_report.click()
        self.assertEqual(studio.rev_sources_path.text(), "")
        self.assertFalse(FakeCrewWorker.instances)

    def test_report_history_exports_selected_edit_offline_and_keeps_run_intact(self):
        win = self.window()
        base = win.workspace_panel.base
        folder = base / "runs" / "history"
        folder.mkdir(parents=True)
        original = "The delay was 20 ms [1]."
        (folder / "08_report.md").write_text(original)
        win._crew_run_dir = str(folder)
        win._load_labs_report_versions()
        win._render_crew_report()
        win.btn_report_history.click()
        studio = win.labs_studio_panel
        self.assertEqual(studio.tabs.currentIndex(), 1)
        studio.w_target_text.setText(original)
        studio.w_proposed_text.setPlainText("The delay was 25 ms [1].")
        studio.w_reason.setText("Updated measurement")
        studio.btn_w_compare.click()
        studio.btn_w_accept.click()
        self.assertIn("v2", studio.btn_w_pdf.text())
        with patch.object(ui_main.storage, "get_api_key", side_effect=AssertionError):
            studio.btn_w_pdf.click()
        self.assertTrue((base / "exports/08_report-v2.pdf").read_bytes().startswith(b"%PDF"))
        studio.btn_w_export.click()
        self.assertIn("25 ms", (base / "exports/08_report-v2.md").read_text())
        self.assertEqual(win._crew_report, original)
        self.assertEqual((folder / "08_report.md").read_text(), original)

    def test_dashboard_sort_keeps_project_and_run_selection(self):
        from core.study_ui import create_project
        win = self.window()
        base = win.workspace_panel.base
        create_project(base, "beta", "Compare durations", 2)
        create_project(base, "alpha", "Survey of methods", 1)
        win._show_home()
        home = win.study_home
        home.projects.sortItems(0, Qt.AscendingOrder)
        home.projects.setCurrentItem(home.projects.topLevelItem(0))
        self.assertEqual(home.projects.currentItem().text(0), "alpha")
        home.projects.sortItems(0, Qt.DescendingOrder)
        home.open_selected.click()
        desk = win.study
        self.assertEqual(desk.panel.project["project_id"], "alpha")

        desk.runs = [
            dict(run_id=key, project_matches_current=True, actual_tokens=count * 100,
                 confirmed_http_attempts=count, execution_status="complete",
                 readiness_state="needs_review", usage_complete=True, rel_dir=f"runs/{key}",
                 pending_gates=[], open_issues=0, resumable=False, has_report=True)
            for key, count in (("first", 10), ("second", 2))
        ]
        desk._run_data()
        desk.history.sortItems(3, Qt.AscendingOrder)
        self.assertEqual(desk.history.topLevelItem(0).text(0), "second")
        desk.history.setCurrentItem(desk.history.topLevelItem(0))
        desk.run_query.setText("first")
        self.assertEqual(desk.history.currentItem().text(0), "first")
        with patch.object(win, "_labs_open_run_path") as open_run:
            desk.open_run.click()
            open_run.assert_called_once_with(str(base / "runs" / "first"))

    def test_home_requires_fresh_selection_and_names_same_question_projects(self):
        from core.study_ui import create_project
        from PySide6.QtTest import QTest

        win = self.window()
        base = win.workspace_panel.base
        question = "Compare the stability of repeated observations."
        create_project(base, "qa-alpha", question, 1)
        create_project(base, "qa-beta", question, 2)
        for i in range(6):
            create_project(base, f"other-{i}", f"Other study {i}?", 1)
        win._show_home()
        home = win.study_home
        home.projects.sortItems(0, Qt.AscendingOrder)
        self.assertFalse(home.open_selected.isEnabled())
        self.assertIsNone(home._selected_project())
        self.assertIn("Select a project", home.selection_title.text())
        # The first selection here is below the original viewport. Its name is
        # explicit and the selected row is scrolled into view rather than hidden.
        far = home.projects.topLevelItem(home.projects.topLevelItemCount() - 1)
        home.projects.setCurrentItem(far)
        APP.processEvents()
        self.assertIs(home._selected_project(), far)
        self.assertEqual(home.selection_title.text(), "Selected: qa-beta")
        self.assertIn(question, home.selection.text())
        self.assertIn("Empirical", home.selection.text())
        self.assertIn("0 files", home.selection.text())
        self.assertIn("Updated", home.selection.text())
        self.assertTrue(home.projects.visualItemRect(far).intersects(home.projects.viewport().rect()))

        # Returning from Advanced tools must not carry an actionable stale row.
        win._open_labs_destination("setup")
        win._show_home()
        APP.processEvents()
        self.assertIs(win.labs_tools.currentWidget(), home)
        self.assertFalse(home.open_selected.isEnabled())
        self.assertIsNone(home._selected_project())
        with patch.object(home, "open_project") as open_project:
            home._open_selected()
            home.query.returnPressed.emit()
            open_project.assert_not_called()

        # Search results with identical titles/questions need a deliberate
        # choice. Narrowing or changing type invalidates the old selection.
        home.query.setText(question)
        self.assertFalse(home.open_selected.isEnabled())
        alpha = next(home.projects.topLevelItem(i)
                     for i in range(home.projects.topLevelItemCount())
                     if home.projects.topLevelItem(i).text(0) == "qa-alpha")
        home.projects.setCurrentItem(alpha)
        self.assertEqual(home.selection_title.text(), "Selected: qa-alpha")
        self.assertIn("Literature", home.selection.text())
        home.query.setText("qa-beta")
        self.assertTrue(alpha.isHidden())
        self.assertFalse(home.open_selected.isEnabled())
        self.assertIsNone(home._selected_project())
        home.query.returnPressed.emit()
        self.assertIs(win.labs_tools.currentWidget(), home)
        home.kind.setCurrentIndex(1)
        self.assertFalse(home.open_selected.isVisible())
        home.kind.setCurrentIndex(0)
        self.assertTrue(home.open_selected.isVisible())
        self.assertFalse(home.open_selected.isEnabled())
        beta = next(home.projects.topLevelItem(i)
                    for i in range(home.projects.topLevelItemCount())
                    if home.projects.topLevelItem(i).text(0) == "qa-beta")
        home.projects.setFocus(Qt.TabFocusReason)
        home.projects.setCurrentItem(beta)
        self.assertTrue(home.open_selected.isEnabled())
        self.assertEqual(home.selection_title.text(), "Selected: qa-beta")
        self.assertEqual(home.open_selected.accessibleName(), "Open project: qa-beta")
        QTest.keyClick(home.projects, Qt.Key_Return)
        APP.processEvents()
        self.assertEqual(win.study.panel.project["project_id"], "qa-beta")
        self.assertEqual(win.study.stage, -1)
        self.assertFalse(FakeCrewWorker.instances)

    def test_analysis_distinguishes_saved_files_from_missing_or_empty_registry(self):
        from core.study_ui import create_project

        win = self.window()
        desk = win.study
        panel = desk.panel
        base = panel.base
        rel = create_project(base, "saved-material-copy-qa", "Review a local measurement.", 2)
        panel.load_project(rel)
        desk.go(3)
        self.assertIn("No measurement files attached", desk.summary.text())
        self.assertEqual(desk.add_or_validate_data.text(), "Add measurements")

        data_path = base / "saved-material-copy-qa.csv"
        data_path.write_text("method,trial,metric,value,unit,trial_status\nbase,1,kappa,0.842,score,succeeded\n",
                             encoding="utf8")
        panel.import_file(data_path, "measurements")
        panel.save_project()
        desk.go(3)
        self.assertIn("Saved measurement files are attached", desk.summary.text())
        self.assertEqual(desk.add_or_validate_data.text(), "Validate saved materials")
        desk.add_or_validate_data.click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertEqual(panel.steps.currentIndex(), 1)

        # This represents a valid registry with no numeric observations. Do
        # not mutate the project's on-disk data just to exercise the copy.
        panel.registry = {"observations": []}
        desk.go(3)
        self.assertIn("Validated inputs contain no observations", desk.summary.text())
        self.assertEqual(desk.add_or_validate_data.text(), "Review materials")
        self.assertFalse(FakeCrewWorker.instances)

    def test_home_project_and_steps_share_a_single_active_location(self):
        from core.study_ui import NewStudy
        with (patch.object(ui_main.MainWindow, "_start_background_work"),
              patch.object(ui_main, "enable_dark_title_bar")):
            win = ui_main.MainWindow()
            self.windows.append(win)
            win.resize(1200, 750)
            win.show()
            APP.processEvents()
            self.assertTrue(win.pages["workflow"].isVisible())
            self.assertTrue(win.nav["workflow"].isChecked())
            self.assertFalse(win.nav["crew"].isChecked())
            win.nav["crew"].click()
            APP.processEvents()
            self.assertFalse(win.nav["workflow"].isChecked())
            self.assertTrue(win.study_home.isVisible())
            self.assertEqual(win.nav["crew"].text(), "Home")
            self.assertFalse(win._project_nav.isVisible())
            win.study_home.routes[0].click()
            dialog = win.findChild(NewStudy)
            dialog.name.setText("sample-project")
            dialog.question.setPlainText("How does sampling affect reported duration?")
            dialog.create.click()
            APP.processEvents()
            self.assertFalse(win._project_nav.isHidden())
            self.assertTrue(win.project_rail.isVisible())
            self.assertFalse(win.nav["crew"].isChecked())
            self.assertFalse(win.btn_labs_setup.isVisible())
            self.assertFalse(win.btn_labs_progress.isVisible())
            self.assertFalse(win.btn_labs_review.isVisible())
            for key in ("idea", "research", "experiment", "analysis", "writer", "reviewer", "overview"):
                win._sidebar_quick_buttons[key].click()
                APP.processEvents()
                self.assertEqual([name for name, control in win._sidebar_quick_buttons.items()
                                  if control.isChecked()], [key])
                self.assertFalse(win.nav["crew"].isChecked())
                self.assertIn("sample-project", win.study_path.text())
            self.assertTrue(win.project_rail.isVisible())
            win.rail_buttons[2].click()
            self.assertEqual(win.study.stage, 2)
            win.study.fields["experiment_notes"].setPlainText("Changed the batch size.")
            win.rail_buttons[3].click()
            self.assertEqual(win.study.book.state["experiment_notes"], "Changed the batch size.")
            self.assertTrue(win.rail_buttons[3].isChecked())
            for height in (500, 750, 1000, 420, 750):
                win.resize(1050, height)
                APP.processEvents()
                links = win._rail_links
                heights = [btn.height() for btn in links]
                self.assertLessEqual(max(heights) - min(heights), 1)
                for btn in links:
                    self.assertTrue(win.project_rail.rect().contains(btn.geometry()))
                    self.assertGreaterEqual(btn.width(), btn.fontMetrics().horizontalAdvance(btn.accessibleName()) + 16)
                for first, second in zip(links, links[1:]):
                    self.assertLess(first.geometry().bottom(), second.geometry().top())
            self.assertEqual(links[0].toolButtonStyle(), Qt.ToolButtonTextUnderIcon)
            win.resize(930, 420)
            win._toggle_workspace()
            APP.processEvents()
            brand = win._sidebar_brand_lbl
            self.assertGreaterEqual(brand.width(), brand.fontMetrics().horizontalAdvance(brand.text()))
            win.rail_switch.click()
            win.resize(1200, 750)
            APP.processEvents()
            win._set_sidebar_mode("compact")
            self.assertTrue(win.project_jump.isVisible())
            win.project_jump.menu().actions()[2].trigger()
            self.assertEqual(win.study.stage, 1)
            win._set_sidebar_mode("hidden")
            self.assertTrue(win.project_jump.isVisible())
            win.project_jump.menu().actions()[0].trigger()
            self.assertEqual(win.study.stage, -1)
            win._set_sidebar_mode("expanded")
            self.assertFalse(win.project_jump.isVisible())
            win.nav["crew"].click()
            self.assertTrue(win.study_home.isVisible())
            self.assertTrue(win.nav["crew"].isChecked())
            self.assertFalse(any(b.isChecked() for b in win._sidebar_quick_buttons.values()))
            home = win.study_home
            self.assertEqual(home.projects.topLevelItemCount(), 1)
            home.query.setText("does not exist")
            self.assertFalse(home.open_selected.isVisible())
            self.assertIn("No matches", home.info.text())
            home.query.setText("sampling")
            home.kind.setCurrentIndex(1)
            self.assertFalse(home.open_selected.isVisible())
            home.kind.setCurrentIndex(0)
            self.assertTrue(home.open_selected.isVisible())
            self.assertFalse(home.open_selected.isEnabled())
            home.projects.setCurrentItem(home.projects.topLevelItem(0))
            home.open_selected.click()
            self.assertTrue(win._sidebar_quick_buttons["overview"].isChecked())
            self.assertFalse(FakeCrewWorker.instances)

    def test_idea_search_approved_queries_to_local_reference_and_reopen(self):
        from core.study_ui import NewStudy
        from core import idea_search
        from test_idea_search import response
        win = self.window()
        desk = win.study
        dialog = NewStudy(win, "How to measure urban tree canopy?", route=1)
        dialog.name.setText("trees")
        dialog.create.click()
        desk.go(0)
        panel = desk.panel
        with patch.object(idea_search.requests, "get", side_effect=response) as send:
            desk.find_papers.click()
            search = desk.search_dialog
            self.assertTrue(search.isVisible())
            self.assertIn("canopy", search.queries.toPlainText())
            self.assertFalse(search.add.isEnabled())
            search.queries.setPlainText("urban tree canopy")
            self.assertEqual(send.call_count, 0)
            search.start.click()
            deadline = time.monotonic() + 8
            while search.running and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(.01)
            self.assertFalse(search.running)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(search.results.topLevelItemCount(), 2)
            self.assertFalse(search.add.isEnabled())
            self.assertEqual(panel.materials.rowCount(), 0)
            search.results.topLevelItem(0).setCheckState(0, Qt.Checked)
            self.assertTrue(search.open_paper.isEnabled())
            search.providers["Crossref"].setChecked(False)
            self.assertFalse(search.add.isEnabled())
            search.providers["Crossref"].setChecked(True)
            search.add.click()
            self.assertIs(win.labs_tools.currentWidget(), panel)
            self.assertEqual(panel.materials.item(0, 1).text(), "reference")
            self.assertFalse(panel.project["materials"])
            panel.save_project()
            panel.validate_inputs()
            self.assertEqual(panel.grants.topLevelItemCount(), 0)
            desk.go(1)
            desk.open_paper_search()
            reopened = desk.search_dialog
            self.assertEqual(reopened.results.topLevelItemCount(), 2)
            self.assertEqual(send.call_count, 2)
            self.assertFalse(FakeCrewWorker.instances)
            reopened.reject()

    def test_paper_search_stops_in_flight_then_resumes_remaining_only(self):
        from threading import Event
        from core.study_ui import NewStudy
        from core import idea_search
        from test_idea_search import response

        win = self.window()
        dialog = NewStudy(win, "Urban tree canopy", route=1)
        dialog.name.setText("stop-search")
        dialog.create.click()
        win.labs_more_actions["agent"].trigger()
        win.labs_studio_panel.btn_find_papers.click()
        search = win.study.search_dialog
        search.queries.setPlainText("urban canopy")
        started, release = Event(), Event()

        def wait_for_stop(url, **kw):
            started.set()
            release.wait(5)
            return response(url, **kw)

        def finish():
            deadline = time.monotonic() + 8
            while search.running and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(.01)
            self.assertFalse(search.running)

        with patch.object(idea_search.requests, "get", side_effect=wait_for_stop) as send:
            search.start.click()
            try:
                self.assertTrue(started.wait(5))
                search.stop.click()
            finally:
                release.set()
            finish()
            self.assertEqual(send.call_count, 1)
            self.assertEqual(search.saved["status"], "stopped")
            self.assertEqual(search.start.text(), "Resume remaining")
            search.start.click()
            finish()
            self.assertEqual(send.call_count, 2)
            self.assertIn("crossref", send.call_args.args[0])
            self.assertEqual(search.saved["status"], "partial")
            self.assertGreater(search.results.topLevelItemCount(), 0)
            win.study.panel.use_project.setChecked(False)
            self.assertIsNone(win.study.search_dialog)

    def test_idea_checks_stay_local_and_design_flows_to_the_first_outline(self):
        from core.study_ui import Notebook, create_project
        win = self.window()
        desk = win.study
        panel = desk.panel
        first = create_project(panel.base, "first-idea", "How do two configurations compare?", 0)
        panel.load_project(first)
        desk.go(0)
        self.assertFalse(desk.save_button.isHidden())
        desk.fields["novelty"].setPlainText("Unverified preliminary idea")
        desk.fields["feasibility"].setPlainText("Confirm access before starting")
        desk.go(1)
        self.assertIn("Confirm access", desk.idea_context.text())
        desk.fields["gap"].setPlainText("Prior studies omit cold starts.")
        desk.fields["design"].setPlainText("Alternate the baseline and candidate.")
        desk.fields["metrics"].setPlainText("Time in seconds")
        desk.go(2)
        self.assertIn("Alternate the baseline", desk.protocol.text())
        self.assertIn("Time in seconds", desk.protocol.text())
        saved = Notebook(panel.base, first, panel.project)
        self.assertEqual(saved.state["novelty"], "Unverified preliminary idea")
        desk.go(4)
        original = (panel.base / desk.book.outline).read_text(encoding="utf8")
        self.assertIn("Prior studies omit", original)
        self.assertIn("Alternate the baseline", original)
        self.assertNotIn("Unverified preliminary", original)
        self.assertNotIn("Confirm access", original)
        desk.go(1)
        desk.fields["gap"].setPlainText("New notes after drafting")
        desk.go(4)
        self.assertEqual((panel.base / desk.book.outline).read_text(encoding="utf8"), original)
        second = create_project(panel.base, "second-idea", "What does earlier work report?", 1)
        panel.load_project(second)
        desk.go(1)
        self.assertTrue(desk.idea_context.isHidden())
        self.assertEqual(desk.idea_context.text(), "")
        self.assertFalse(desk.fields["design"].toPlainText())
        self.assertIn("exclude", desk.fields["design"].placeholderText())
        self.assertFalse(FakeCrewWorker.instances)

    def test_study_project_notebook_routes_and_workspace_isolation(self):
        from core.study_ui import NewStudy, Notebook, create_project
        win = self.window()
        desk = win.study
        panel = desk.panel
        dialog = NewStudy(win, "Compare repeated trials and report the limitations.", route=2)
        dialog.name.setText("study-one")
        dialog.create.click()
        self.assertIs(win.labs_tools.currentWidget(), desk)
        desk.go(1)
        self.assertEqual(desk.stage, 1)
        desk.fields["method"].setPlainText("Repeat each trial twice.")
        desk.forward.click()
        self.assertEqual(desk.stage, 2)
        first = panel.relative
        book = Notebook(panel.base, first, panel.project)
        self.assertEqual(book.state["method"], "Repeat each trial twice.")
        with self.assertRaises(ValueError):
            create_project(panel.base, "study-one", "Duplicate project", 1)
        second = create_project(panel.base, "study-two", "Review the published findings.", 1)
        panel.load_project(second)
        desk.go(1)
        self.assertTrue(desk.literature)
        self.assertFalse(desk.fields["method"].toPlainText())
        desk.fields["notes"].setPlainText("Literature review note")
        desk.forward.click()
        studio = win.labs_studio_panel
        self.assertEqual(studio.tabs.currentIndex(), 1)
        self.assertIn("Literature review note", studio.w_reader.toPlainText())
        self.assertNotIn("Repeat each trial", studio.w_reader.toPlainText())
        desk.forward.click()
        self.assertEqual(studio.tabs.currentIndex(), 0)
        self.assertEqual(studio.rev_ms_path.text(), desk.book.outline)
        studio.btn_export_checked.menu().actions()[0].trigger()
        output = panel.base / "exports" / (Path(desk.book.outline).stem + "-v1.md")
        self.assertIn("Literature review note", output.read_text(encoding="utf8"))
        studio.w_proposed_text.setPlainText("Keep this change")
        panel.load_project(first)
        desk.go(1)
        self.assertEqual(desk.fields["method"].toPlainText(), "Repeat each trial twice.")
        with patch.object(ui_main.QMessageBox, "question", return_value=ui_main.QMessageBox.No):
            desk.go(4)
        self.assertEqual(studio.w_proposed_text.toPlainText(), "Keep this change")
        with patch.object(ui_main.QMessageBox, "question", return_value=ui_main.QMessageBox.Yes):
            desk.go(4)
        self.assertIn("Repeat each trial twice.", studio.w_reader.toPlainText())
        desk.go(-1)
        self.assertEqual(desk.resume.text(), "Continue writing")
        self.assertFalse(FakeCrewWorker.instances)

    def test_project_sources_to_related_work_review_and_checked_export(self):
        from core.study_ui import create_project
        from test_studio_requests import _finish_task
        win = self.window()
        desk = win.study
        panel = desk.panel
        base = panel.base
        base.mkdir(parents=True, exist_ok=True)
        question = "How does calibration affect latency?"
        relative = create_project(base, "readings", question, 1)
        record = json.loads((base / relative).read_text())
        record["materials"] = [
            {"id": "article", "role": "reference", "path": "article, one.txt"},
            {"id": "private", "role": "idea", "path": "local.txt"},
        ]
        (base / relative).write_text(json.dumps(record))
        (base / "article, one.txt").write_text("Latency declined after calibration in one trial.")
        (base / "local.txt").write_text("Local project notes must stay separate.")
        panel.load_project(relative)
        desk.go(1)
        desk.fields["method"].setPlainText("Compare the published findings.")
        desk.synthesize.click()
        studio = win.labs_studio_panel
        self.assertEqual(studio.tabs.currentIndex(), 3)
        self.assertEqual(desk.active_key, "research")
        self.assertEqual(studio.a_goal.text(), question)
        self.assertNotIn("local.txt", studio.a_sources.text())
        self.assertFalse(studio.a_mode.currentData())
        self.assertIsNone(studio._agent_runner)
        studio.btn_a_plan.click()
        studio.btn_a_approve.click()
        studio.btn_a_run.click()
        _finish_task(studio)
        self.assertIn("Ready for review", studio.a_status.text())
        plan_id = studio._agent_plan["plan_id"]
        draft = base / desk.book.outline
        self.assertFalse(draft.exists())
        other = create_project(base, "other", question, 1)
        panel.load_project(other)
        self.assertIsNone(studio._agent_plan)
        studio._open_pilot(plan_id)
        studio.btn_a_propose.click()
        self.assertIn("Reopen", studio.a_status.text())
        self.assertFalse(draft.exists())
        panel.load_project(relative)
        desk.go(1)
        desk.synthesize.click()
        studio._open_pilot(plan_id)
        studio.btn_a_propose.click()
        self.assertEqual(studio.tabs.currentIndex(), 1, studio.a_status.text())
        self.assertEqual(studio.w_ms_path.text(), desk.book.outline)
        self.assertIn("Compare the published findings.", studio.w_reader.toPlainText())
        self.assertTrue(studio.btn_w_accept.isEnabled(), studio.w_status.text())
        self.assertEqual(len(studio._draft_store.versions), 1)
        studio.btn_w_accept.click()
        self.assertEqual(len(studio._draft_store.versions), 2, studio.w_status.text())
        desk.forward.click()
        self.assertEqual(studio.tabs.currentIndex(), 0)
        self.assertEqual(studio._review_report["version_id"], "v2")
        self.assertEqual([s["path"] for s in studio._review_report["sources"]], ["article, one.txt"])
        for action in studio.btn_export_checked.menu().actions()[:2]:
            action.trigger()
        output = base / "exports" / (draft.stem + "-v2.md")
        self.assertIn("Latency declined", output.read_text(encoding="utf8"))
        self.assertNotIn("Latency declined", draft.read_text(encoding="utf8"))
        self.assertTrue(output.with_suffix(".pdf").read_bytes().startswith(b"%PDF"))
        self.assertFalse(FakeCrewWorker.instances)

    def test_study_approved_table_reaches_local_draft_and_pdf_notes_stay_local(self):
        from PySide6.QtWidgets import QDialog, QLineEdit
        from core import research_results as results
        win = self.window()
        desk = win.study
        self.load_results(win)
        panel = desk.panel
        panel.validate_inputs()
        desk.go(3)
        self.assertTrue(desk.transfer_table.isHidden())
        panel.reviewer.setText("Researcher")
        panel.observations.topLevelItem(0).setCheckState(0, Qt.Checked)
        panel.approve_selected()
        desk.go(3)
        self.assertFalse(desk.transfer_table.isHidden())
        desk.transfer_table.click()
        table = results.render_observations(panel.registry, panel.project_state["approval"]["selected_ids"])
        self.assertIn(table, desk.fields["interpretation"].toPlainText())
        desk.go(1)
        paper = panel.base / "paper.pdf"
        ui_main.report_to_pdf("A research note.", str(paper), api_key="")
        with patch.object(ui_main.QFileDialog, "getOpenFileName", return_value=(str(paper), "")):
            desk.read_pdf()
        reader = next(d for d in desk.findChildren(QDialog) if d.windowTitle() == "paper.pdf")
        reader.findChild(QLineEdit).setText("Baseline evidence")
        next(b for b in reader.findChildren(QPushButton) if b.text() == "Add to literature notes").click()
        reader.close()
        self.assertIn("p. 1", desk.fields["notes"].toPlainText())
        desk.go(4)
        self.assertIn("Baseline evidence", win.labs_studio_panel.w_reader.toPlainText())
        self.assertIn(table, win.labs_studio_panel.w_reader.toPlainText())
        self.assertFalse(FakeCrewWorker.instances)

    def test_writing_exports_recheck_the_approved_table_and_its_origin(self):
        from core import project_results, version_exports
        win = self.window()
        desk, studio = win.study, win.labs_studio_panel
        self.load_results(win, approve=True)
        desk.go(3)
        desk.transfer_table.click()
        desk.go(4)
        base = desk.panel.base
        path, version = studio._selected_draft()
        version_exports.verify(base, path, version)
        table = desk.fields["interpretation"].toPlainText()
        without_origin = table[table.index("| ID | Method |"):]
        with self.assertRaisesRegex(ValueError, "origin"):
            project_results.verify_draft(base, path, without_origin)
        with self.assertRaisesRegex(ValueError, "one complete table"):
            project_results.verify_draft(base, path, table + "\n\n" + without_origin)
        source = base / "data/trials.jsonl"
        source.write_bytes(source.read_bytes().replace(b"0.125", b"0.155"))
        with patch.object(studio, "_save_draft") as save:
            for fmt in ("md", "pdf", "zip"):
                studio._export_version(fmt)
                self.assertIn("Export blocked", studio.w_status.text())
            save.assert_not_called()
        with self.assertRaises(ValueError):
            version_exports.verify(base, path, version)
        self.assertFalse(list((base / "exports").glob("*-v1.*")))

    def test_local_approval_requires_explicit_confirmation_for_current_project_text(self):
        from core.study_ui import create_project
        win = self.window()
        desk, studio = win.study, win.labs_studio_panel
        panel = desk.panel
        project = create_project(panel.base, "local-review", "What did the sources cover?", 1)
        panel.load_project(project)
        desk.go(1)
        draft = panel.base / desk.book.outline
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.write_bytes(b"# Report\n\nThis review describes the screening procedure.\n")
        desk.go(5)
        self.assertTrue(studio.local_approval.isVisible(), studio.rev_status.text())
        with patch.object(studio, "_ask_local_reviewer", return_value="") as ask:
            studio.local_approval.trigger()
            ask.assert_called_once()
        self.assertFalse(list((panel.base / "exports").glob("*/approval.json")))
        with patch.object(studio, "_ask_local_reviewer", return_value="Reader"):
            studio.local_approval.trigger()
        copies = list((panel.base / "exports").glob("*/approval.json"))
        self.assertEqual(len(copies), 1, studio.rev_status.text())
        self.assertEqual((copies[0].parent / "report.md").read_bytes(), draft.read_bytes())
        studio.rev_version.setCurrentIndex(1)
        studio.btn_check_locally.click()
        self.assertFalse(studio.local_approval.isVisible())
        self.assertFalse(FakeCrewWorker.instances)

    def test_renewed_observation_approval_invalidates_the_open_signoff_even_for_same_numbers(self):
        from core import manuscript_reviewer, project_results, project_signoff
        win = self.window()
        self.load_results(win, approve=True)
        desk = win.study
        desk.go(3)
        panel = desk.panel
        path = desk.book.outline
        table, digest = project_results.snapshot(panel.base, panel.relative, path)
        draft = panel.base / path
        draft.parent.mkdir(parents=True, exist_ok=True)
        draft.write_bytes(table.encode())
        report = manuscript_reviewer.check_locally(table, manuscript_path=path, version_id="v1")
        _, binding = project_signoff.preview(panel.base, report, [])
        self.assertEqual(binding["observation_approval_sha256"], digest)
        panel.reviewer.setText("Second reader")
        panel.approve_selected()
        self.assertEqual(project_results.snapshot(panel.base, panel.relative, path)[0], table)
        with self.assertRaisesRegex(ValueError, "changed during approval"):
            project_signoff.save(panel.base, report, [], binding, "Author")
        self.assertFalse(list((panel.base / "exports").glob("*/approval.json")))

    def test_reapprove_before_first_draft_refreshes_only_the_generated_table(self):
        win = self.window()
        desk = win.study
        self.load_results(win, approve=True)
        desk.go(3)
        notes = desk.fields["interpretation"]
        notes.setPlainText("First observation 🧪")
        desk.transfer_table.click()
        notes.appendPlainText("Keep these limitations.")
        desk.go(1)
        panel = desk.panel
        path = panel.base / "data/trials.jsonl"
        path.write_bytes(path.read_bytes().replace(b"0.125", b"0.155"))
        panel.validate_inputs()
        panel.reviewer.setText("Reader")
        panel.observations.topLevelItem(0).setCheckState(0, Qt.Checked)
        panel.approve_selected()
        desk.go(3)
        desk.transfer_table.click()
        refreshed = notes.toPlainText()
        self.assertEqual(refreshed.count("0.155"), 1, desk.notice.text())
        self.assertNotIn("0.125", refreshed)
        self.assertTrue(refreshed.startswith("First observation 🧪"))
        self.assertTrue(refreshed.endswith("Keep these limitations."))
        notes.setPlainText(refreshed.replace("0.155", "0.001"))
        desk.transfer_table.click()
        self.assertIn("edited", desk.notice.text())
        self.assertIn("0.001", notes.toPlainText())
        notes.setPlainText(refreshed)
        desk.go(4)
        self.assertEqual(win.labs_studio_panel.w_reader.toPlainText().count("0.155"), 1)

    def test_approved_results_can_update_an_existing_draft_only_through_verified_comparison(self):
        from core import project_results
        win = self.window()
        desk, studio = win.study, win.labs_studio_panel
        self.load_results(win, approve=True)
        panel = desk.panel
        desk.go(1)
        desk.fields["method"].setPlainText("Compare repeated measurements.")
        desk.go(4)
        draft = panel.base / desk.book.outline
        original = draft.read_bytes()
        desk.go(3)
        self.assertFalse(desk.propose_table.isHidden())
        desk.propose_table.click()
        self.assertEqual(studio.tabs.currentIndex(), 1)
        self.assertTrue(studio.btn_w_accept.isEnabled(), studio.w_status.text())
        self.assertIn("0.125", studio.w_proposed_text.toPlainText())
        self.assertEqual(draft.read_bytes(), original)
        studio.btn_w_reject.click()
        self.assertFalse(studio.w_proposed_text.toPlainText())
        self.assertFalse(studio.w_reason.text())
        self.assertFalse(studio._draft_store.pending_proposals)
        desk.go(3)
        desk.propose_table.click()
        self.assertTrue(studio.btn_w_accept.isEnabled(), studio.w_status.text())
        store = studio._draft_store
        # A hand-crafted transfer cannot use the exemption for approved data.
        patch = studio._active_proposal
        forged = store.create_proposal(start=patch.start, end=patch.end, reason="Changed",
            proposed_excerpt=patch.proposed_excerpt.replace("0.125", "0.999"),
            origin=project_results.ORIGIN, allowed_source_ids=patch.allowed_source_ids)
        with self.assertRaises(ValueError):
            store.accept_proposal(forged)
        store.reject_proposal(forged)
        studio.btn_w_accept.click()
        self.assertEqual(len(store.versions), 2, studio.w_status.text())
        self.assertFalse(store.current_version["reviewed_draft"])
        self.assertIn("Compare repeated measurements.", store.current_version["content"])
        desk.go(5)
        self.assertEqual(studio._review_report["version_id"], "v2", studio.rev_status.text())
        path = panel.base / "data/trials.jsonl"
        path.write_text(path.read_text().replace("0.125", "0.155"))
        studio.btn_export_checked.menu().actions()[0].trigger()
        self.assertIsNone(studio._review_report)
        self.assertFalse((panel.base / "exports" / (draft.stem + "-v2.md")).exists())
        panel.validate_inputs()
        panel.reviewer.setText("Reader")
        panel.observations.topLevelItem(0).setCheckState(0, Qt.Checked)
        panel.approve_selected()
        desk.go(3)
        desk.propose_table.click()
        self.assertTrue(studio.btn_w_accept.isEnabled(), studio.w_status.text())
        self.assertIn("0.155", studio.w_proposed_text.toPlainText())
        changed = path.read_bytes()
        path.write_bytes(changed.replace(b"0.155", b"0.250"))
        studio.btn_w_accept.click()
        self.assertIn("blocked", studio.w_status.text())
        self.assertTrue(studio.btn_w_reject.isEnabled())
        self.assertFalse(studio.btn_w_accept.isEnabled())
        self.assertEqual(len(store.versions), 2)
        path.write_bytes(changed)
        studio.btn_w_load.click()
        studio.btn_w_pending.click()
        studio.btn_w_accept.click()
        new = studio._draft_store.current_version
        self.assertEqual(new["version_id"], "v3", studio.w_status.text())
        self.assertEqual(new["content"].count("0.155"), 1)
        self.assertNotIn("0.125", new["content"])
        self.assertEqual(draft.read_bytes(), original)
        self.assertFalse(FakeCrewWorker.instances)

    def test_statistics_use_visible_approved_conditions_and_recheck_data_on_return(self):
        from research_fixtures import observation
        win = self.window()
        self.load_results(win)
        desk = win.study
        panel = desk.panel
        path = panel.base / "data/trials.jsonl"
        rows = []
        for i, value in enumerate(("1", "3", None, "20", "999")):
            row = observation(id=f"trial-{i}", run_id=f"run-{i}", value=value)
            row.pop("binding")
            if value is None:
                row.update(trial_status="failed", reason="timeout")
            if i == 3:
                row["conditions"]["batch_size"] = 2
            rows.append(json.dumps(row))
        path.write_text("\n".join(rows) + "\n", encoding="utf8")
        panel.validate_inputs()
        panel.reviewer.setText("Reader")
        for i in range(panel.observations.topLevelItemCount()):
            item = panel.observations.topLevelItem(i)
            if item.data(0, Qt.UserRole) != "trial-4":
                item.setCheckState(0, Qt.Checked)
        panel.approve_selected()
        desk.go(3)
        grid = desk.statistics
        self.assertFalse(grid.isHidden(), desk.stats_hint.text())
        self.assertEqual(grid.topLevelItemCount(), 2)
        self.assertEqual(desk.matrix.topLevelItemCount(), 2)
        first = grid.topLevelItem(0)
        self.assertEqual([first.text(i) for i in range(2, 8)], ["2", "1", "0", "1", "2", "3"])
        self.assertEqual(grid.topLevelItem(1).text(6), "20")
        desk.obs_scope.setCurrentIndex(2)
        self.assertEqual(grid.topLevelItemCount(), 1)
        self.assertEqual(grid.topLevelItem(0).text(6), "—")
        desk.obs_scope.setCurrentIndex(4)
        self.assertTrue(grid.isHidden())
        desk.obs_scope.setCurrentIndex(0)
        desk.obs_query.setText("trial-1")
        self.assertEqual(grid.topLevelItem(0).text(6), "3")
        desk.go(1)
        path.write_bytes(path.read_bytes().replace(b"999", b"888"))
        desk.go(3)
        self.assertTrue(grid.isHidden())
        self.assertEqual(grid.topLevelItemCount(), 0)
        self.assertTrue(desk.transfer_table.isHidden())
        self.assertIn("Validate", desk.stats_hint.text())

    def test_study_analysis_groups_units_and_keeps_failed_trials(self):
        from core.study_ui import create_project
        win = self.window()
        desk = win.study
        panel = desk.panel
        base = win.workspace_panel.base
        rel = create_project(base, "measure", "How do the two groups compare?", 2)
        records = [dict(id=f"obs-{i}", experiment_id="test", run_id=f"run-{i}", method="Trial",
                   dataset="sample", split="test", metric="duration", value=n, unit=unit, direction="lower",
                   trial_status="succeeded" if n else "failed", reason=None if n else "timeout",
                   aggregation="raw") for i, (unit, n) in enumerate([("ms", 10), ("ms", None), ("s", 4)])]
        (base / "results.json").write_text(json.dumps({"observations": records}))
        panel.load_project(rel)
        panel.import_file(base / "results.json", "measurements")
        panel.save_project()
        panel.validate_inputs()
        desk.go(3)
        self.assertEqual(desk.groups.count(), 2)
        self.assertEqual(desk.matrix.topLevelItemCount(), 1)
        first = desk.matrix.topLevelItem(0)
        self.assertEqual(first.text(2), "Failed")
        self.assertEqual(first.text(3), "10")
        desk.matrix.setCurrentItem(first, 2)
        self.assertIn("timeout", desk.detail.text())
        desk.matrix_mode.click()
        self.assertFalse(desk.table.isHidden())
        self.assertEqual(desk.table.topLevelItemCount(), 2)
        self.assertEqual(desk.table.topLevelItem(0).text(5), "Not approved")
        desk.table.setCurrentItem(desk.table.topLevelItem(1))
        self.assertIn("timeout", desk.detail.text())
        self.assertIsNone(desk.table.itemWidget(desk.table.currentItem(), 2))
        self.assertIn("ms", desk.table.headerItem().text(1))
        desk.obs_scope.setCurrentIndex(2)
        self.assertTrue(desk.table.topLevelItem(0).isHidden())
        desk.obs_query.setText("obs-0")
        self.assertIn("No matches", desk.detail.text())
        desk.obs_query.clear()
        desk.obs_scope.setCurrentIndex(0)
        desk.groups.setCurrentIndex(1)
        self.assertEqual(desk.table.topLevelItemCount(), 1)
        self.assertFalse(FakeCrewWorker.instances)

    def test_project_shortcut_loads_selected_materials_without_starting(self):
        win = self.window()
        base = win.workspace_panel.base
        base.mkdir(parents=True, exist_ok=True)
        (base / "research_project.json").write_text(json.dumps({
            "schema": 1, "project_id": "test-study", "question": "What is the duration?",
            "mode": "literature_synthesis", "materials": [],
        }))
        win.labs_setup.projects.click()
        win.labs_projects_panel.btn_next_action.click()
        self.assertIs(win.labs_tools.currentWidget(), win.study)
        self.assertEqual(win.study.stage, -1)
        self.assertEqual(win.txt_question.toPlainText(), "What is the duration?")
        self.assertTrue(win.txt_question.isReadOnly())
        win.labs_setup.projects.click()
        win.labs_projects_panel.btn_open_materials.click()
        panel = win.workspace_panel.research_panel
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertEqual(panel.relative, "research_project.json")
        self.assertEqual(panel.question.text(), "What is the duration?")
        self.assertFalse(FakeCrewWorker.instances)

    def test_research_profile_enables_discovery_without_execution(self):
        win = self.window()
        win.txt_question.setPlainText("Collect and compare public evidence about urban warming.")
        win._on_crew_start()
        self.assertTrue(FakeCrewWorker.instances[-1].options["autonomous_web"])
        self.assertFalse(FakeCrewWorker.instances[-1].options["run_experiments"])
        self.assertEqual(FakeCrewWorker.instances[-1].options["task_kind"], "survey")
        self.assertTrue(FakeCrewWorker.instances[-1].options["gates_enabled"])

    def test_new_ui_always_requires_review_despite_legacy_preferences(self):
        storage.set_setting("crew_gates", False)  # former default is migrated
        storage.set_setting("crew_semi_autonomous", False)
        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertTrue(worker.options["gates_enabled"])
        self.assertFalse(hasattr(win, "chk_gate"))
        self.assertEqual(len(win.labs_setup.radios), 2)

    def test_review_exposes_draft_and_stops_the_running_indicator(self):
        run = self.saved_run("run-review", {"schema": 1, "status": "awaiting_approval"})
        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        win._on_gate({"stage": "quality", "title": "Final draft review", "run_dir": str(run),
                      "summary": "Inspect the draft before completing this run.",
                      "limits": {"max_requests": 80, "budget_mode": "balanced", "experiments": False},
                      "artifacts": ["08_report.md", "readiness.json"]})
        self.assertTrue(win.gate_panel.isVisible())
        self.assertFalse(win._crew_activity_timer.isActive())
        self.assertFalse(win.hud.active)
        self.assertIn("Awaiting your approval", win.lbl_crew_run_status.text())
        self.assertIn("80 requests", win.lbl_gate_body.text())
        self.assertIn("Saved report", win._crew_report)
        self.assertEqual(win.crew_tabs.currentIndex(), 1)
        count = win.crew_artifacts_layout.count()
        win.btn_gate_ok.click()
        self.assertTrue(worker.decision)
        self.assertTrue(win._crew_activity_timer.isActive())
        self.assertTrue(win.hud.active)
        worker.running = False
        worker.done.emit({"status": "awaiting_approval", "dir": str(run), "calls": 1, "tokens": 10})
        self.assertFalse(win.gate_panel.isVisible())
        self.assertFalse(win._crew_activity_timer.isActive())
        self.assertIn("Resume", win.lbl_crew_run_status.text())
        self.assertEqual(win.crew_artifacts_layout.count(), count)

    def load_results(self, win, *, approve=False, derivations=True):
        from research_fixtures import project_fixture
        panel = win.workspace_panel.research_panel
        project = project_fixture(workspace.ensure_layout())
        panel.load_project("research_project.json")
        if approve:
            panel.validate_inputs()
            panel.reviewer.setText("Researcher")
            panel.observations.topLevelItem(0).setCheckState(0, Qt.Checked)
            panel.approve_selected()
            for i in range(panel.artifacts.topLevelItemCount()):
                item = panel.artifacts.topLevelItem(i)
                if item.data(0, Qt.UserRole)["kind"] != "raw":
                    item.setSelected(True)
            panel.derivations.setChecked(derivations)
            panel.grant_selected()
        return project

    def fill_topic(self, win):
        base = workspace.ensure_layout()
        (base / "notes.md").write_text("Only for the topic", encoding="utf8")
        win.txt_question.setPlainText("How does heat affect city blocks?")
        win.labs_setup.requests.setValue(43)
        win.workspace_panel.inputs = ["notes.md"]
        win.workspace_panel._inputs_changed()
        win._crew_pending_ctx = "Private topic history"
        win._crew_pending_seeds = [{"title": "Urban heat"}]
        win.lbl_crew_ctx.setText("Saved topic context")
        win.crew_ctx_row.show()
        return base

    def assert_topic(self, win):
        self.assertEqual(win.txt_question.toPlainText(), "How does heat affect city blocks?")
        self.assertFalse(win.txt_question.isReadOnly())
        self.assertEqual(win.workspace_panel.inputs, ["notes.md"])
        self.assertEqual(win.labs_setup.files_layout.count(), 1)
        self.assertEqual(win._crew_pending_ctx, "Private topic history")
        self.assertEqual(win._crew_pending_seeds, [{"title": "Urban heat"}])
        self.assertFalse(win.crew_ctx_row.isHidden())
        self.assertEqual(win.labs_setup.requests.value(), 43)

    def test_project_question_is_pinned_for_start_completion_and_return_to_topic(self):
        from PySide6.QtTest import QTest
        for key, status in ((False, "ok"), (True, "error")):
            with self.subTest(enter=key, status=status):
                win = self.window()
                self.fill_topic(win)
                panel = win.workspace_panel.research_panel
                observed = []
                panel.projectChanged.connect(lambda _: observed.append(panel.use_project.isChecked()))
                project = self.load_results(win, approve=True)
                self.assertEqual(observed, [True])
                self.assertEqual(win.txt_question.toPlainText(), project["question"])
                self.assertTrue(win.txt_question.isReadOnly())
                self.assertEqual(win.labs_setup.materials.text(), "Edit in Materials")
                self.assertTrue(win.crew_ctx_row.isHidden())
                self.assertEqual(win.labs_setup.files_layout.count(), 0)
                self.assertEqual(win.workspace_panel.inputs, [])
                self.assertFalse(win.workspace_panel.use_btn.isEnabled())
                win.labs_setup.requests.setValue(62)
                started = len(FakeCrewWorker.instances)
                if key:
                    QTest.keyClick(win.txt_question, Qt.Key_Return)
                else:
                    win.btn_crew_run.click()
                self.assertEqual(len(FakeCrewWorker.instances), started + 1)
                worker = FakeCrewWorker.instances[-1]
                self.assertEqual(worker.question, project["question"])
                self.assertEqual(worker.options["chat_context"], "")
                self.assertEqual(worker.options["seed_papers"], [])
                self.assertEqual(worker.options["workspace_files"], [])
                self.assertEqual(worker.options["max_requests"], 62)
                worker.running = False
                worker.done.emit({"status": status, "question": worker.question})
                worker.finished.emit()
                self.assertTrue(win.txt_question.isReadOnly())
                win.labs_setup.radios["literature_synthesis"].click()
                self.assert_topic(win)

    def test_reloading_a_project_in_the_same_workflow_does_not_replace_a_draft(self):
        win = self.window()
        self.fill_topic(win)
        panel = win.workspace_panel.research_panel
        win.labs_setup.radios["paper_from_existing_results"].click()
        win.txt_question.setPlainText("My unsaved writing question")
        project = self.load_results(win)
        other = dict(project, project_id="second", question="What changes for the second trial?")
        (panel.base / "second.json").write_text(json.dumps(other), encoding="utf8")
        panel.load_project("second.json")
        self.assertEqual(win.txt_question.toPlainText(), other["question"])
        self.assertTrue(win.txt_question.isReadOnly())
        panel.use_project.setChecked(False)
        self.assertEqual(win.txt_question.toPlainText(), "My unsaved writing question")
        self.assertFalse(win.txt_question.isReadOnly())
        with patch.object(storage, "get_api_key", side_effect=AssertionError("Not ready")):
            win._on_crew_start()
        self.assertFalse(panel.use_project.isChecked())
        self.assertFalse(FakeCrewWorker.instances)
        win.labs_setup.radios["literature_synthesis"].click()
        self.assert_topic(win)

    def test_literature_project_blocks_loose_inputs_and_unlinks_for_chat(self):
        from types import SimpleNamespace
        win = self.window()
        base = self.fill_topic(win)
        panel = win.workspace_panel.research_panel
        project = dict(schema=1, project_id="survey", mode="literature_synthesis",
                       question="Review the selected literature.", materials=[])
        (base / "survey.json").write_text(json.dumps(project), encoding="utf8")
        panel.load_project("survey.json")
        self.assertEqual(win.txt_question.toPlainText(), project["question"])
        self.assertTrue(win.txt_question.isReadOnly())
        self.assertTrue(win.labs_setup.attach.isHidden())
        win.workspace_panel.inputsChanged.emit(["other.md"])
        self.assertEqual(win.labs_setup.files_layout.count(), 0)
        win.labs_setup.materials.click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        panel.use_project.click()
        self.assert_topic(win)
        panel.use_project.click()
        self.assertTrue(win.txt_question.isReadOnly())
        win.conv = {"messages": []}
        win._chosen = lambda: ([], [], [])
        win._ai_busy = False
        win._send_to_crew(SimpleNamespace(text="A new excerpt", user_text="A chat question"))
        self.assertFalse(panel.use_project.isChecked())
        self.assertFalse(win.txt_question.isReadOnly())
        self.assertEqual(win.txt_question.toPlainText(), "How does heat affect city blocks?")
        self.assertEqual(win.workspace_panel.inputs, ["notes.md"])
        self.assertIn("A new excerpt", win._crew_pending_ctx)

    def test_workspace_switch_restores_only_the_draft_owned_by_that_workspace(self):
        win = self.window()
        first = self.fill_topic(win)
        other = self.base / "other"
        other.mkdir()
        workspace.set_root(other)
        with patch.object(storage, "get_api_key", side_effect=AssertionError("Stale workspace")):
            win._on_crew_start()
        self.assertFalse(FakeCrewWorker.instances)
        win._workspace_changed()
        self.assertEqual(win.txt_question.toPlainText(), "")
        self.assertEqual(win._crew_pending_ctx, "")
        self.assertEqual(win._crew_pending_seeds, [])
        self.assertEqual(win.workspace_panel.inputs, [])
        win.txt_question.setPlainText("Unrelated workspace topic")
        workspace.set_root(first)
        win._workspace_changed()
        self.assert_topic(win)
        workspace.set_root(other)
        win._workspace_changed()
        self.assertEqual(win.txt_question.toPlainText(), "Unrelated workspace topic")

    def test_leaving_linked_results_drops_the_workspace_binding_and_keeps_topic(self):
        win = self.window()
        first = self.fill_topic(win)
        self.load_results(win, approve=True)
        other = self.base / "other"
        other.mkdir()
        workspace.set_root(other)
        win._workspace_changed()
        self.assertFalse(win.txt_question.isReadOnly())
        self.assertFalse(win.workspace_panel.research_panel.use_project.isChecked())
        self.assertEqual(win.txt_question.toPlainText(), "")
        win.labs_setup.radios["literature_synthesis"].click()
        self.assertFalse(win._crew_pending_ctx)
        workspace.set_root(first)
        win._workspace_changed()
        self.assert_topic(win)

    def test_unsaved_project_and_changed_display_block_before_worker_or_key(self):
        win = self.window()
        self.load_results(win, approve=True)
        panel = win.workspace_panel.research_panel
        with patch.object(storage, "get_api_key", side_effect=AssertionError("Project not ready")):
            panel.project_path.setText("different.json")
            win._on_crew_start()
            self.assertIn("save", win.labs_setup.error.text().lower())
            panel.project_path.setText(panel.relative)
            panel.question.setText("Uncommitted changes")
            win._on_crew_start()
            self.assertIn("save", win.labs_setup.error.text().lower())
            panel.question.setText(panel.project["question"])
            win.txt_question.setPlainText("A question that was never reviewed.")
            win._on_crew_start()
            self.assertIn("question", win.labs_setup.error.text().lower())
        self.assertFalse(FakeCrewWorker.instances)

    def test_existing_results_require_validated_project_and_use_frozen_inputs(self):
        win = self.window()
        win.labs_setup.radios["paper_from_existing_results"].setChecked(True)
        win.txt_question.setPlainText("Write from the supplied experiment results.")
        win._on_crew_start()
        self.assertEqual(FakeCrewWorker.instances, [])
        self.assertTrue(win.labs_setup.error.text())
        project = self.load_results(win, approve=True)
        win._on_crew_start()
        self.assertEqual(FakeCrewWorker.instances[-1].question, project["question"])
        options = FakeCrewWorker.instances[-1].options
        self.assertEqual(options["task_kind"], "paper")
        self.assertEqual(options["research_mode"], "paper_from_existing_results")
        self.assertFalse(options["autonomous_web"])
        self.assertFalse(options["run_experiments"])
        self.assertEqual(options["workspace_files"], [])
        self.assertTrue(options["gates_enabled"])

    def test_agent_events_spin_only_while_active_and_preserve_error(self):
        from core.crew import Step
        from PySide6.QtCore import QPoint
        win = self.window()
        win.btn_labs_progress.click()
        APP.processEvents()
        with patch("core.labs_ui.reduced_motion", return_value=False):
            for index in range(30):
                win._on_crew_step(Step("writer", f"Completed model request {index}", ok=True))
                APP.processEvents()
            win._on_crew_step(Step("agent", "Literature Agent", ok=True, node="literature", state="running"))
            APP.processEvents()
            row = win.agent_progress.rows[1]
            self.assertEqual(row.state, "running")
            self.assertTrue(row.indicator.timer.isActive())
            viewport = win.crew_timeline_scroll.viewport()
            top = row.mapTo(viewport, QPoint()).y()
            self.assertGreaterEqual(top, 0)
            self.assertLessEqual(top + row.height(), viewport.height())
            win._on_crew_step(Step("agent", "Literature Agent", ok=True, node="literature", state="succeeded"))
            self.assertEqual(row.state, "succeeded")
            self.assertFalse(row.indicator.timer.isActive())
            win._on_gate({"stage": "literature", "summary": "Review selected sources."})
            self.assertEqual(row.state, "waiting")
            self.assertFalse(row.indicator.timer.isActive())
            win._on_crew_step(Step("agent", "Literature Agent", node="literature", state="error"))
            self.assertEqual(row.state, "error")
            self.assertFalse(row.indicator.timer.isActive())
            win._on_crew_done({"status": "needs_review", "execution_status": "error"})
            self.assertEqual(row.state, "error")

    def test_reduced_motion_and_stop_keep_agent_status_without_animation(self):
        from core.crew import Step
        from PySide6.QtCore import QAbstractAnimation
        win = self.window()
        with patch("core.labs_ui.reduced_motion", return_value=True):
            win._set_crew_run_status("running", "Đang xử lý")
            self.assertFalse(win._crew_activity_timer.isActive())
            win._on_crew_step(Step("agent", "Literature Agent", ok=True, node="literature", state="running"))
            row = win.agent_progress.rows[1]
            self.assertEqual(row.state, "running")
            self.assertFalse(row.indicator.timer.isActive())
            win._on_crew_step(Step("agent", "Literature Agent", ok=True, node="literature", state="succeeded"))
            self.assertEqual(row.animation.state(), QAbstractAnimation.Stopped)
            self.assertEqual(row._fill.name().upper(), "#E6F3EC")
            win._on_gate({"stage": "literature", "summary": "Review selected sources."})
            win._on_crew_done({"status": "stopped", "execution_status": "stopped"})
            self.assertEqual(row.state, "paused")
            self.assertFalse(row.indicator.timer.isActive())

    def test_send_to_labs_shares_only_previewed_history_ending_at_selected_answer(self):
        from types import SimpleNamespace
        win = self.window()
        win._ai_busy = False
        messages = [{"role": "user" if i % 2 == 0 else "assistant", "text": f"turn-{i}"}
                    for i in range(12)]
        messages[2]["text"] += "a" * 1400 + "hidden-tail"
        win.conv = {"id": "one", "messages": messages}
        win.txt_question.setPlainText("A question I have already written.")
        selected = {"title": "Source", "url": "https://example.org"}
        win._chosen = lambda: ([selected], [], [])
        answer = SimpleNamespace(text="turn-7", user_text="turn-6", message_index=7, conversation_id="one")
        win._send_to_crew(answer)
        preview = win._crew_pending_ctx
        self.assertIn("6 messages", win.lbl_crew_ctx.text())
        self.assertIn("turn-2", preview)
        self.assertIn("turn-7", preview)
        for hidden in ("turn-0", "turn-1", "turn-8", "turn-9", "hidden-tail"):
            self.assertNotIn(hidden, preview)
        selected["title"] = "edited elsewhere"
        self.assertEqual(win._crew_pending_seeds[0]["title"], "Source")
        self.assertEqual(win.txt_question.toPlainText(), "A question I have already written.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["chat_context"], preview)
        self.assertEqual(worker.options["seed_papers"][0]["title"], "Source")
        self.assertEqual(win._crew_pending_ctx, "")
        self.assertEqual(win._crew_pending_seeds, [])
        worker.running = False

    def test_changed_conversation_and_removed_context_do_not_leak_into_start(self):
        from types import SimpleNamespace
        win = self.window()
        win._ai_busy = False
        win.conv = {"id": "new", "messages": [{"role": "user", "text": "unrelated"},
                                                {"role": "assistant", "text": "same reply"}]}
        win._chosen = lambda: ([], [], [])
        answer = SimpleNamespace(text="same reply", user_text="A previous question",
                                 message_index=1, conversation_id="old")
        win._send_to_crew(answer)
        self.assertNotIn("unrelated", win._crew_pending_ctx)
        self.assertIn("same reply", win._crew_pending_ctx)
        win._clear_crew_context()
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["chat_context"], "")
        self.assertEqual(worker.options["seed_papers"], [])
        worker.running = False

    def test_sensitive_selected_content_is_rejected_without_spawning_or_erasing_inputs(self):
        win = self.window()
        text = "Compare these studies for my survey."
        win.txt_question.setPlainText(text)
        win._crew_pending_seeds = [{"title": "sk-or-v1-" + "b" * 45}]
        with patch.object(win.labs_setup, "show_error") as show:
            win._on_crew_start()
        self.assertIn("credential", show.call_args.args[0])
        self.assertNotIn("bbb", show.call_args.args[0])
        self.assertEqual(win.txt_question.toPlainText(), text)
        self.assertEqual(FakeCrewWorker.instances, [])

    def test_finished_crew_releases_inputs_without_clearing_a_new_run(self):
        import gc
        import weakref

        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        previous = FakeCrewWorker.instances.pop()
        previous.running = False
        win._on_crew_start()
        current = FakeCrewWorker.instances.pop()
        previous.finished.emit()
        self.assertIs(win._crew_worker, current)
        self.assertNotIn(previous, win._workers)
        self.assertIn(current, win._workers)
        current.running = False
        current.finished.emit()
        self.assertIsNone(win._crew_worker)
        self.assertNotIn(current, win._workers)
        refs = [weakref.ref(previous), weakref.ref(current)]
        del previous, current
        gc.collect()
        self.assertTrue(all(ref() is None for ref in refs))

    def test_only_current_worker_can_open_a_live_gate(self):
        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        stale = FakeCrewWorker("previous", "", {})
        stale.gate.connect(win._on_gate)
        stale.gate.emit({"stage": "plan", "gate_id": "old"})
        self.assertFalse(win.gate_panel.isVisible())
        worker.gate.emit({"stage": "quality", "gate_id": "live", "title": "<b>review</b>"})
        self.assertTrue(win.gate_panel.isVisible())
        self.assertEqual(win.lbl_gate_title.textFormat(), Qt.PlainText)
        win.btn_gate_ok.click()
        self.assertEqual(worker.last_gate_id, "live")
        self.assertTrue(worker.decision)
        win._gate_decide(False)
        self.assertTrue(worker.decision)
        worker.running = False

    def test_attached_files_are_bounded_and_never_overwrite_changed_snapshots(self):
        from core.labs_ui import attach_text_files
        workspace.ensure_layout(base=self.base)
        source = self.base / "measurements.csv"
        source.write_text("metric,value\naccuracy,0.8\n", encoding="utf-8")
        selected = attach_text_files([source], self.base, [])
        self.assertEqual(len(selected), 1)
        target = self.base / selected[0]
        self.assertEqual(source.read_bytes(), target.read_bytes())
        self.assertEqual(attach_text_files([source], self.base, selected), selected)
        target.write_text("human edits", encoding="utf-8")
        with self.assertRaises(ValueError):
            attach_text_files([source], self.base, [])
        self.assertEqual(target.read_text(encoding="utf-8"), "human edits")

    def test_resume_keeps_saved_human_review_when_setup_is_autonomous(self):
        run = self.saved_run("run-semi-autonomous", {
            "schema": 1, "status": "awaiting_approval", "semi_autonomous": True,
            "gates_required": True, "options": {"question": "Continue the saved research question."}})
        storage.set_setting("crew_semi_autonomous", False)
        win = self.window()
        win._on_crew_start(resume_from=str(run))
        self.assertTrue(FakeCrewWorker.instances[-1].options["gates_enabled"])

    def test_stop_reaches_research_worker_while_saved_runs_are_loading(self):
        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        for index in range(win._LABS_RUNS_PAGE_SIZE + 1):
            self.saved_run(f"run-{index:03}", None)
        with patch.object(win, "_run") as scheduled:
            win._show_labs_tool(win.labs_runs_page)
            self.assertTrue(win._catalog_loading)
            _, loaded, _, _ = scheduled.call_args.args
            self.assertTrue(win.btn_crew_stop.isEnabled())
            win.btn_crew_stop.click()
            self.assertTrue(worker.stop_flag["stop"])
            loaded({})
            self.assertFalse(win.btn_crew_stop.isEnabled())
            self.assertFalse(win.btn_labs_resume.isEnabled())
        worker.running = False
        worker.done.emit({"status": "stopped", "calls": 0, "tokens": 0})
        worker.finished.emit()

    def test_close_cancels_active_research_and_waits_for_saved_progress(self):
        from PySide6.QtGui import QCloseEvent
        win = self.window()
        win.txt_question.setPlainText("Compare published evidence for two methods.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        event = QCloseEvent()
        win.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertTrue(worker.stop_flag["stop"])
        self.assertTrue(win.isVisible())
        worker.running = False
        worker.done.emit({"status": "stopped", "calls": 0, "tokens": 0})
        worker.finished.emit()
        APP.processEvents()
        self.assertFalse(win.isVisible())

    def test_polish_findings_are_loaded_and_shown_in_the_ui(self):
        win = self.window()
        path = self.base / "qc_findings.json"
        path.write_text(json.dumps([{"line": 7, "severity": "high", "message": "Missing citation"}]),
                        encoding="utf-8")
        win._polish_result = {"qc_path": str(path)}
        win._render_polish_findings()
        self.assertIn("7: Missing citation", win.lbl_qc.toolTip())

    def test_conversation_click_is_handled_by_the_same_filter_as_scrolling(self):
        from PySide6.QtCore import QEvent
        win = self.window()
        label = QLabel("Saved conversation")
        label.setProperty("cid", "saved-conversation")
        with patch.object(win, "_select_conversation") as select:
            self.assertTrue(win.eventFilter(label, QEvent(QEvent.MouseButtonPress)))
            select.assert_called_once_with("saved-conversation")
        label.deleteLater()

    def test_quota_header_updates_used_and_total_without_manual_refresh(self):
        win = self.window()
        with patch.object(ui_main.budget.BUDGET, "snapshot", return_value={
                "calls": 4, "day_used": 104, "cap": 1000,
                "day_remaining": 896, "crew_remaining": 836, "chat_reserve": 60}):
            win._quota_timer.timeout.emit()
        self.assertIn("<b>104</b>/1000", win.lbl_quota.text())
        self.assertIn("<b>896</b> left", win.lbl_quota.text())
        self.assertIn("left for labs 836", win.lbl_quota.toolTip())
        self.assertIn("07:00 Vietnam", win.lbl_quota.toolTip())

    def test_packaging_checks_never_start_automatic_quota_workers(self):
        win = ui_main.MainWindow(offline_check=True)
        self.windows.append(win)
        win.show()
        APP.processEvents()
        self.assertFalse(win._startup_work.isActive())
        win._refresh_quota.reset_mock()
        win._set_page("crew")
        win._quota_timer.timeout.emit()
        win._refresh_quota.assert_not_called()
        self.assertTrue(win.pages["crew"].isVisible())
        self.assertTrue(win.close())

    def test_quota_sync_is_due_on_new_day_and_stops_on_navigation(self):
        win = self.window()
        win._quota_last_attempt = ui_main.time.monotonic()
        win._quota_attempt_day = ui_main.budget.utc_date()
        win._refresh_quota.reset_mock()
        win._tick_quota()
        win._refresh_quota.assert_not_called()
        with patch.object(ui_main.budget, "utc_date", return_value="2099-01-01"):
            win._tick_quota()
        win._refresh_quota.assert_called_once_with(automatic=True)
        self.assertTrue(win._quota_timer.isActive())
        win._set_page("news")
        self.assertFalse(win._quota_timer.isActive())
        win._refresh_quota.reset_mock()
        win._tick_quota()
        win._refresh_quota.assert_not_called()

    def saved_run(self, name, checkpoint):
        path = self.base / "workspace" / "runs" / name
        (path / "context").mkdir(parents=True)
        if checkpoint is not None:
            checkpoint = dict(checkpoint)
            if checkpoint.get("schema") == 1:
                checkpoint.setdefault("workflow_version", PROTOCOL.WORKFLOW_VERSION)
                checkpoint.setdefault("workspace_id", ui_main.RS.initialize_workspace_identity(path.parent.parent))
            (path / "context" / "checkpoint.json").write_text(json.dumps(checkpoint), encoding="utf-8")
        (path / "run.json").write_text(json.dumps({"task_kind": "survey"}), encoding="utf-8")
        (path / "08_report.md").write_text("# Saved report\n\nExisting evidence only.", encoding="utf-8")
        return path

    def test_claim_evidence_matches_draft_lines_and_only_shows_verified_excerpts(self):
        from core.research_quality_data import claim_review
        from core.research_quality_ui import ClaimReviewDialog

        run = self.saved_run("run-evidence", {"schema": 1, "status": "paused"})
        text = "Repeat this claim."
        report = text + "\n" + text
        (run / "08_report.md").write_text(report, encoding="utf-8")
        quote = "Demo quotation"
        source = {"id": "source1", "source_ref": "P1A", "kind": "paper_abstract",
                  "text": quote + " hidden rest"}
        source["sha256"] = PROTOCOL.digest(source["text"])
        ledger = run / "evidence_ledger.json"
        ledger.write_text(json.dumps({"sources": [source]}), encoding="utf-8")
        audit = {"report_sha256": PROTOCOL.digest(report), "assigned": 2, "assessed": 1,
                 "unresolved": ["second"], "coverage_complete": False, "claims": [
                     {"claim_ref": "first", "claim": text, "grounded": True, "verdict": "supported",
                      "claim_span": {"start": len(text) + 1, "end": len(report)},
                      "source_id": source["id"], "source_sha256": source["sha256"],
                      "quote": quote, "quote_span": {"start": 0, "end": len(quote)}, "quote_found": True},
                     {"claim_ref": "second", "claim": text, "assessment_status": "no_eligible_evidence",
                      "claim_span": {"start": 0, "end": len(text)}, "verdict": "uncertain",
                      "evidence_binding_issue": "Missing citation"}]}
        (run / "08d_article_audit.json").write_text(json.dumps(audit), encoding="utf-8")
        record = claim_review(run, "original", report)
        self.assertIn("Claims assessed: 1/2", record["summary"])
        self.assertIn("Uncertain: 0", record["summary"])
        dialog = ClaimReviewDialog(record)
        self.assertIn("Missing evidence · Line 1", dialog.details.toPlainText())
        self.assertIn("Missing citation", dialog.details.toPlainText())
        dialog.search.setText("supported")
        self.assertEqual(dialog.claims.count(), 1)
        self.assertIn("Line 2", dialog.details.toPlainText())
        self.assertIn(quote, dialog.details.toPlainText())
        self.assertNotIn("hidden rest", dialog.details.toPlainText())
        dialog.close()
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        with patch.object(ClaimReviewDialog, "exec", return_value=0) as show:
            win.btn_claim_evidence.click()
            until = time.monotonic() + 5
            while not show.called and time.monotonic() < until:
                APP.processEvents()
                time.sleep(.01)
            show.assert_called_once()
        (run / "08_report_polished.md").write_text("Other", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "No matching"):
            claim_review(run, "revised", "Other")
        with self.assertRaisesRegex(ValueError, "draft changed"):
            claim_review(run, "original", "Other")
        source["text"] += " changed"
        ledger.write_text(json.dumps({"sources": [source]}), encoding="utf-8")
        stale = claim_review(run, "original", report)
        self.assertIn("totals withheld", stale["summary"])
        self.assertEqual([r["status"] for r in stale["rows"]], ["Unverified", "Missing evidence"])
        self.assertFalse(stale["rows"][0]["quotes"])

    def test_evidence_ledger_preview_omits_large_source_bodies(self):
        win = self.window()
        answer = win._crew_section("Evidence Ledger")
        source_text = "long source body " * 20000
        payload = json.dumps({"sources": [{"id": "demo-source", "text": source_text}], "claims": []})
        win._populate_crew_artifact(answer, "evidence_ledger.json", payload)
        labels = answer.frame.findChildren(QLabel)
        preview = "\n".join(label.text() for label in labels)
        self.assertIn("Source bodies omitted", preview)
        self.assertIn(str(len(source_text)), preview)
        self.assertNotIn(source_text, preview)

    def test_standard_labs_omits_dev_tools_and_preserves_comparisons(self):
        win = self.window()
        self.assertNotIn("benchmark", win.labs_more_actions)
        self.assertFalse(hasattr(win, "pipeline_benchmark_panel"))
        self.assertEqual(list(win._quality.comparisons),
                         ["Descriptive saved source review", "Matched engine PDF study"])
        win._set_workspace_busy(True)
        win._set_workspace_busy(False)
        self.assertFalse(win._workspace_busy())

    def test_benchmark_results_remain_scrollable_in_compact_layout(self):
        win = self.window(development=True)
        self.assertIn("Controlled Labs benchmark ablation", win._quality.comparisons)
        panel = win.pipeline_benchmark_panel
        scroll = win.pipeline_benchmark_scroll
        win.labs_more_actions["benchmark"].trigger()
        self.assertIs(scroll, win.labs_utility_stack.currentWidget())
        for width in (768, 1024, 1440):
            win.resize(width, 800)
            APP.processEvents()
            scroll.ensureWidgetVisible(panel.results)
            APP.processEvents()
            self.assertGreaterEqual(panel.results.height(), 140)
            self.assertGreaterEqual(scroll.viewport().height(), 140)
            self.assertTrue(panel.results.isVisible())
        self.assertEqual(win.lbl_labs_tool_page.text(), "Benchmark")

    def test_unvalidated_draft_is_not_green_done(self):
        win = self.window()
        for status, validated in (("needs_review", False), ("ok", False), ("ok", None)):
            win._on_crew_done({"status": status, "validation_passed": validated, "calls": 3, "tokens": 100})
            self.assertIn("Draft needs review", win.crew_timeline.text())
            self.assertEqual(win.lbl_crew_run_status.property("state"), "warning")
            self.assertFalse(win._crew_activity_timer.isActive())

    def test_labs_task_spins_while_running_and_marks_completed_steps_green(self):
        from types import SimpleNamespace

        win = self.window()
        win.txt_question.setPlainText("Compare evidence across published studies.")
        win._on_crew_start()
        self.assertEqual(win.lbl_crew_run_status.property("state"), "running")
        self.assertTrue(win._crew_activity_timer.isActive())
        first_frame = win.lbl_crew_run_status.text()
        win._tick_crew_run_status()
        self.assertNotEqual(win.lbl_crew_run_status.text(), first_frame)

        win._on_crew_step(SimpleNamespace(
            ok=True, title="Literature review", model="demo-model", seconds=1.0,
            tokens=12, note="completed", reasoning="", output=""))
        self.assertIn("Literature review", win.crew_timeline.text())
        self.assertIn(ui_design.SLATE["success"], win.crew_timeline.text())
        self.assertEqual(win.lbl_crew_run_status.property("state"), "running")
        self.assertTrue(win._crew_activity_timer.isActive())

        win._on_crew_done({"status": "ok", "validation_passed": True,
                           "calls": 3, "tokens": 100})
        self.assertEqual(win.lbl_crew_run_status.property("state"), "success")
        self.assertIn("Reviewed draft", win.lbl_crew_run_status.text())
        self.assertIn("Independently verify", win.lbl_crew_run_status.text())
        self.assertFalse(win._crew_activity_timer.isActive())
        win.crew_tabs.setCurrentIndex(1)
        self.assertTrue(win.lbl_crew_run_status.isVisible())

    def test_labs_styles_work_before_the_application_stylesheet_is_loaded(self):
        import runpy

        # Startup falls back to inline styling if the bundled QSS is missing.
        # Load a fresh palette without disturbing the running Qt application.
        design = runpy.run_path(ui_design.__file__)
        self.assertIn(design["SLATE"]["ink"], design["question_stylesheet"]())
        self.assertEqual(design["SLATE"], ui_design.SLATE)

    def test_blue_theme_is_the_default(self):
        from PySide6.QtGui import QColor

        with patch.object(storage, "get_setting", side_effect=lambda key, default="": default):
            styles = ui_design.theme_stylesheet()
        palette = ui_design.SLATE
        self.assertIn(f"QMainWindow {{ background: {palette['canvas']}; }}", styles)
        self.assertIn(f"color: {palette['ink']}", styles)
        self.assertGreaterEqual(QColor(palette["canvas"]).lightness(), 235)
        self.assertGreaterEqual(QColor(palette["surface"]).lightness(), 245)
        self.assertLessEqual(QColor(palette["ink"]).lightness(), 55)
        self.assertEqual(palette["chart_line"], "#006ABD")
        self.assertEqual(palette["chart_bg"], "#FFFFFF")
        self.assertEqual(ui_design.theme_stylesheet(False), styles)

    def test_green_line_graph_and_low_request_limit_saved(self):
        from PySide6.QtGui import QPixmap
        from core.labs_ui import run_options
        from core.study_ui import GreenLineGraph

        graph = GreenLineGraph()
        graph.resize(480, 168)
        graph.set_series([("B-01", 0.842), ("B-02", 0.855), ("B-03", 0.879)], title="Cohen kappa", unit="k")
        pm = QPixmap(graph.size())
        graph.render(pm)
        self.assertFalse(pm.isNull())

        win = self.window()
        win.labs_setup.requests.setValue(6)
        self.assertEqual(win.labs_setup.requests.value(), 6)
        self.assertEqual(storage.get_setting("labs_requests_v1"), 6)
        opts = run_options("literature_synthesis", 3000, 6)
        self.assertEqual(opts["max_requests"], 6)

    def test_empirical_study_starts_research_and_explicitly_switches_to_writing(self):
        from core.study_ui import NewStudy
        from core import research_project as RP

        win = self.window()
        win._show_home()
        win.study_home.routes[0].click()
        dialog = win.findChild(NewStudy)
        question = "How does repeated sampling affect the variance of our measurements?"
        dialog.name.setText("empirical-phase")
        dialog.question.setPlainText(question)
        dialog.create.click()
        APP.processEvents()
        panel = win.workspace_panel.research_panel
        rel = panel.relative
        self.assertEqual(panel.project["study_intent"], "empirical")
        self.assertEqual(panel.project["mode"], "literature_synthesis")
        self.assertEqual(win.study.stage, -1)
        self.assertFalse(win.study.literature)
        self.assertEqual(win.btn_crew_run.text(), "Start research")
        self.assertEqual(win.study.resume.text(), "Plan research")
        win.study.resume.click()
        self.assertEqual(win.study.stage, 1)
        self.assertEqual(win.study.next_stage, 2)
        win.study.fields["method"].setPlainText("Compare two synthetic conditions.")
        win.study.forward.click()
        self.assertEqual(win.study.stage, 2)

        # Reopen via Home; intent is persisted independently of the research job.
        win._show_home()
        row = next(win.study_home.projects.topLevelItem(i)
                   for i in range(win.study_home.projects.topLevelItemCount())
                   if win.study_home.projects.topLevelItem(i).text(0) == "empirical-phase")
        self.assertEqual(row.text(2), "Empirical")
        win.study_home.projects.setCurrentItem(row)
        win.study_home.open_selected.click()
        self.assertFalse(win.study.literature)
        self.assertEqual(win.btn_crew_run.text(), "Start research")
        win.study.go(0)
        win._show_labs_tool(win.labs_setup_scroll)
        self.assertEqual(win.labs_setup.workflow(), "literature_synthesis")
        self.assertEqual(win.txt_question.toPlainText(), question)
        win.labs_setup.start_run.click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertIn("Can't start research:", panel.feedback.text())
        panel.validate_inputs()
        self.assertEqual(panel.registry["observations"], [])
        with self.assertRaises(PermissionError):
            panel.start_options()
        # This synthetic fixture only grants its question, not results. The
        # research phase can proceed after ordinary consent, with zero measurements.
        panel.reviewer.setText("Offline QA fixture")
        panel.artifacts.topLevelItem(0).setSelected(True)
        panel.grant_selected()
        self.assertEqual(panel.start_options()["research_mode"], "literature_synthesis")
        self.assertFalse(FakeCrewWorker.instances)
        win._show_labs_tool(win.labs_setup_scroll)

        # Clicking the opposite job proposes a change without saving or unlinking.
        win.labs_setup.radios["paper_from_existing_results"].click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertEqual(panel.steps.currentIndex(), 0)
        self.assertEqual(panel.mode.currentData(), "paper_from_existing_results")
        self.assertEqual(RP.load_project(panel.base, rel)["mode"], "literature_synthesis")
        self.assertTrue(panel.use_project.isChecked())
        self.assertIn("Save project", panel.feedback.text())
        panel.save_btn.click()
        APP.processEvents()
        self.assertEqual(RP.load_project(panel.base, rel)["study_intent"], "empirical")
        self.assertEqual(panel.project["mode"], "paper_from_existing_results")
        self.assertTrue(win.study.linked)
        win.study.go(1)
        self.assertFalse(win.study.literature)
        self.assertEqual(win.study.next_stage, 2)
        self.assertEqual(win.study.fields["method"].toPlainText(), "Compare two synthetic conditions.")
        self.assertEqual(win.btn_crew_run.text(), "Start writing")
        self.assertEqual(win.txt_question.toPlainText(), question)
        self.assertEqual(win.labs_setup.workflow(), "paper_from_existing_results")
        # Actual CTA must keep the write-phase material/approval barrier.
        win.btn_crew_run.click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertIn("Validate research materials", panel.feedback.text())
        self.assertFalse(FakeCrewWorker.instances)
        panel.validate_inputs()
        with self.assertRaises((ValueError, PermissionError)):
            panel.start_options()

        # Phase switching back is explicit, preserving empirical navigation.
        win._show_labs_tool(win.labs_setup_scroll)
        win.labs_setup.radios["literature_synthesis"].click()
        self.assertEqual(panel.mode.currentData(), "literature_synthesis")
        panel.save_btn.click()
        win.study.go(3)
        self.assertFalse(win.study.literature)
        self.assertEqual(win.btn_crew_run.text(), "Start research")
        self.assertEqual(win.txt_question.toPlainText(), question)
        self.assertTrue(win.study.write_from_results.isVisibleTo(win.study))
        win.study.write_from_results.click()
        self.assertEqual(panel.mode.currentData(), "paper_from_existing_results")
        self.assertEqual(panel.project["mode"], "literature_synthesis")
        self.assertFalse(FakeCrewWorker.instances)

    def test_test_an_idea_keeps_empirical_intent_request_limit_six_contrast_and_csv_autodetect(self):
        from PySide6.QtGui import QColor, QPalette
        from core import run_spec as RS
        from core.labs_ui import AgentRow, _agent_row_colors
        from core.study_ui import NewStudy

        with self.assertRaisesRegex(RS.RunSpecError, "between 1 and 400"):
            RS.RunLimits(words=3000, requests=0)

        # (3) Run progress AgentRow card fill contrast on light theme across all states
        ink_l = QColor(ui_design.SLATE["ink"]).lightness()
        for state in ("idle", "running", "succeeded", "error", "waiting", "paused"):
            fill, _border = _agent_row_colors(state)
            self.assertGreaterEqual(abs(ink_l - fill.lightness()), 140,
                                    f"Low contrast on AgentRow state={state}")
        row_widget = AgentRow("Direction")
        row_widget.set_state("paused", "Stopped at Research direction")
        self.assertGreater(row_widget._fill.lightness(), 210)

        # Alternate row palette color must stay light on light theme
        alt = APP.palette().color(QPalette.AlternateBase)
        self.assertGreater(alt.lightness(), 210)

        win = self.window()
        win._show_home()
        win.study_home.routes[0].click()
        dialog = win.findChild(NewStudy)
        question = "How does canonical prompt-order pinning affect inter-run variance?"
        dialog.name.setText("lab-flow-01")
        dialog.question.setPlainText(question)
        dialog.create.click()
        APP.processEvents()

        # (1) Test an idea stays empirical (keeps Experiment stage), opens Overview
        self.assertEqual(win.study.stage, -1)
        self.assertFalse(win.study.literature)
        win.study.go(1)
        APP.processEvents()
        self.assertNotIn("skips experiments", win.study.guidance.text())
        self.assertEqual(win.study.next_stage, 2)

        # Configure AI run keeps question when switching workflow; plan button opens Research plan
        win._show_labs_tool(win.labs_setup_scroll)
        APP.processEvents()
        self.assertEqual(win.txt_question.toPlainText(), question)
        win.labs_setup.radios["literature_synthesis"].click()
        APP.processEvents()
        self.assertEqual(win.txt_question.toPlainText(), question)
        win.labs_setup.plan.click()
        APP.processEvents()
        self.assertIsNone(win.findChild(NewStudy))
        self.assertEqual(win.study.stage, 1)

        # (2) Contextual blocker message + Sharing reviewer field + unlinked Configure AI run navigation
        win._show_labs_tool(win.labs_setup_scroll)
        win.labs_setup.radios["literature_synthesis"].click()
        win._labs_materials_blocker(ValueError("Validate research materials before starting"))
        self.assertIn("Can't start research:", win.workspace_panel.research_panel.feedback.text())
        panel0 = win.workspace_panel.research_panel
        panel0.validate_inputs()
        panel0.steps.setCurrentIndex(3)
        panel0.artifacts.topLevelItem(0).setSelected(True)
        with self.assertRaisesRegex(ValueError, "Reviewer field above"):
            panel0.grant_selected()
        panel0.use_project.setChecked(False)
        APP.processEvents()
        self.assertTrue(win.btn_labs_setup.isVisible())

        # Standalone Research a topic with limit=6 starts cleanly & stopped view exposes Resume in Saved runs
        win._show_labs_tool(win.labs_setup_scroll)
        win.labs_setup.requests.setValue(6)
        win.labs_setup.start_run.click()
        APP.processEvents()
        self.assertTrue(FakeCrewWorker.instances)
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["max_requests"], 6)
        self.assertEqual(worker.question, question)
        win._crew_run_dir = str(win.workspace_panel.base / "runs" / "stopped-demo")
        win._on_crew_stop()
        worker.running = False
        worker.done.emit({"status": "stopped", "execution_status": "stopped",
                          "dir": win._crew_run_dir, "question": question})
        worker.finished.emit()
        APP.processEvents()
        self.assertTrue(win.btn_labs_saved_runs.isVisible())

        # (3/CSV) Six-row CSV auto-detects mapping, clarifies missing_conditions, approves, renders graph+matrix+legend
        base = win.workspace_panel.base
        csv_path = base / "trials_test.csv"
        csv_path.write_text(
            "method,trial,metric,value,unit,trial_status\n"
            "baseline_freeform,1,kappa,0.842,score,succeeded\n"
            "canonical_order,2,kappa,0.855,score,succeeded\n"
            "long_context_4k,3,kappa,0.849,score,succeeded\n"
            "json_rubric_v2,4,kappa,0.871,score,succeeded\n"
            "math_ablation,5,kappa,0.859,score,succeeded\n"
            "pinned_anchor,6,kappa,0.879,score,succeeded\n",
            encoding="utf8",
        )
        win._show_home()
        win.study_home.routes[2].click()
        dialog2 = win.findChild(NewStudy)
        dialog2.name.setText("lab-csv-01")
        dialog2.question.setPlainText("Compare Cohen's kappa stability across six judge configs.")
        dialog2.create.click()
        APP.processEvents()

        panel = win.workspace_panel.research_panel
        panel.import_file(csv_path, "measurements")
        self.assertTrue(panel.mapping_editor.text().strip())
        panel.save_project()
        panel.validate_inputs()
        self.assertEqual(len(panel.registry["observations"]), 6)
        self.assertIn("observations can still be approved", panel.findings.toPlainText())
        for i in range(panel.observations.topLevelItemCount()):
            panel.observations.topLevelItem(i).setCheckState(0, Qt.Checked)
        panel.reviewer.setText("QA Reviewer")
        panel.approve_selected()

        win.study.go(3)
        APP.processEvents()
        self.assertFalse(hasattr(win.study, "trend_graph"))
        self.assertEqual(win.study.matrix.topLevelItemCount(), 6)
        self.assertIn("darker blue indicates a higher value", win.study.detail.text())
        self.assertFalse(hasattr(win.study, "journal_chart"))

        # (4) Advanced tools icon & text alignment in More menu stylesheet
        qss = ui_design.theme_stylesheet()
        self.assertIn("QMenu#labsMenu::icon { padding-left: 34px; }", qss)
        self.assertIn("QMenu#labsMenu::item { background: transparent; padding: 9px 32px 9px 33px; border-radius: 6px; }", qss)
        self.assertIn("QTreeWidget#researchObservations::item:alternate", qss)

    def test_imported_results_next_step_and_matrix_filters_stay_in_sync(self):
        from core.study_ui import NewStudy

        win = self.window()
        desk = win.study
        win._show_home()
        win.study_home.routes[2].click()
        dialog = win.findChild(NewStudy)
        dialog.name.setText("chart-filter-qa")
        dialog.question.setPlainText("Compare Cohen's kappa stability across six configurations.")
        dialog.create.click()
        APP.processEvents()
        panel = win.workspace_panel.research_panel

        desk.go(-1)  # Existing-results creation opens Analysis; inspect Overview explicitly.
        self.assertEqual(desk.stage, -1)
        self.assertEqual(panel.project["mode"], "paper_from_existing_results")
        self.assertNotEqual(panel.project.get("study_intent"), "empirical")
        self.assertEqual(desk.resume.text(), "Add results")
        self.assertIn("Validate the inputs", desk.recommendation.text())
        desk.resume.click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertEqual(panel.steps.currentIndex(), 1)
        self.assertEqual(panel.import_role.currentData(), "measurements")
        csv_path = panel.base / "chart-filter-test.csv"
        csv_path.write_text(
            "method,trial,metric,value,unit,trial_status\n"
            "baseline_freeform,1,kappa,0.842,score,succeeded\n"
            "canonical_order,2,kappa,0.855,score,succeeded\n"
            "long_context_4k,3,kappa,0.849,score,succeeded\n"
            "json_rubric_v2,4,kappa,0.871,score,succeeded\n"
            "math_ablation,5,kappa,0.859,score,succeeded\n"
            "pinned_anchor,6,kappa,0.879,score,succeeded\n",
            encoding="utf8",
        )
        panel.import_file(csv_path, "measurements")
        panel.save_project()
        desk.go(-1)
        self.assertEqual(desk.resume.text(), "Validate results")
        desk.resume.click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertEqual(panel.steps.currentIndex(), 1)
        panel.validate_inputs()
        desk.go(3)
        APP.processEvents()

        self.assertFalse(desk.approved)
        self.assertEqual(desk.matrix.topLevelItemCount(), 6)

        # Filter across both matrix and list to exactly one
        # observation, then zero; dismiss the filter and recover all six.
        for show_list in (False, True):
            if desk.matrix_mode.isChecked() != show_list:
                desk.matrix_mode.click()
            desk.obs_query.setText("json_rubric_v2")
            APP.processEvents()
            self.assertEqual(desk.table.currentItem().text(3), "4")
            self.assertIn("Trial 4", desk.detail.text())
            if show_list:
                selected = desk.table.currentItem()
                self.assertEqual(selected.text(3), "4")
                self.assertEqual(selected.text(4), "Succeeded")
                self.assertEqual(desk.table.headerItem().text(3), "Trial ID")
            else:
                self.assertEqual(desk.matrix.topLevelItemCount(), 1)
                self.assertEqual(desk.matrix.headerItem().text(1), "Slot 1")
                self.assertIn("not the trial ID", desk.matrix.headerItem().toolTip(1))
                self.assertIn("Trial 4", desk.matrix.topLevelItem(0).toolTip(1))
            desk.obs_query.setText("no-such-trial")
            APP.processEvents()
            self.assertTrue(desk.table.isHidden() and desk.matrix.isHidden())
            self.assertIn("No matches", desk.detail.text())
            desk.obs_query.clear()
            desk.obs_scope.setCurrentIndex(3)  # No approved observations.
            self.assertTrue(desk.table.isHidden() and desk.matrix.isHidden())
            desk.obs_scope.setCurrentIndex(0)
            self.assertEqual(desk.table.topLevelItemCount(), 6)
            self.assertFalse(FakeCrewWorker.instances)

    def test_private_labs_tab_bars_are_not_exposed(self):
        win = self.window()
        self.assertFalse(win.labs_tools.tabBar().isVisible())
        self.assertFalse(win.crew_tabs.tabBar().isVisible())

    def test_model_role_choice_is_saved_restored_and_sent_to_worker(self):
        win = self.window()
        role = "writer"
        chosen = ui_main.budget.ROLE_MODELS[role][-1]
        combo = win.labs_model_role_combos[role]
        combo.setCurrentIndex(combo.findData(chosen))
        self.assertEqual(storage.get_setting("labs_role_models"), {role: chosen})
        restored = self.window()
        self.assertEqual(restored.labs_model_role_combos[role].currentData(), chosen)
        win.txt_question.setPlainText("Compare evidence from published research.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["role_models"][role][0], chosen)
        self.assertGreaterEqual(len(worker.options["role_models"][role]), 2)
        self.assertEqual(ui_main.budget.ROLE_MODELS[role][0], "nvidia/nemotron-3.5-super-vl:free")
        combo.setCurrentIndex(0)
        self.assertEqual(storage.get_setting("labs_role_models"), {})

    def test_scan_controls_sync_settings_and_scan_interval_persists(self):
        win = self.window()
        page = win._build_settings_page()
        win.chk_labs_model_scan.setChecked(False)
        self.assertFalse(win.chk_model_refresh.isChecked())
        self.assertFalse(storage.get_setting("models_auto_refresh"))
        win.chk_model_refresh.setChecked(True)
        self.assertTrue(win.chk_labs_model_scan.isChecked())
        win.cbo_labs_model_scan_hours.setCurrentIndex(win.cbo_labs_model_scan_hours.findData(12))
        self.assertEqual(storage.get_setting("models_scan_hours"), 12)
        page.deleteLater()

    def test_automatic_scan_scheduler_only_starts_when_due(self):
        from core import model_catalog
        win = self.window()
        with patch.object(win, "_on_model_refresh") as start:
            with patch.object(model_catalog, "automatic_scan_due", return_value=False):
                win._maybe_scan_models()
            start.assert_not_called()
            with patch.object(model_catalog, "automatic_scan_due", return_value=True):
                win._maybe_scan_models()
            start.assert_called_once_with(automatic=True)

    def test_settings_catalog_and_pool_are_separate_and_visibility_controls_persist(self):
        from PySide6.QtTest import QTest
        from core import model_catalog

        class DeferredScan(QObject):
            done = Signal(object)
            failed = Signal(str)
            finished = Signal()
            instances = []

            def __init__(self, fn):
                super().__init__()
                self.fn = fn
                self.instances.append(self)

            def start(self):
                pass

            def isInterruptionRequested(self):
                return False

            def finish(self):
                try:
                    result = self.fn()
                except Exception as exc:
                    self.failed.emit(str(exc))
                else:
                    self.done.emit(result)
                self.finished.emit()

        def item(mid, name, prompt="0"):
            return {"id": mid, "name": name, "context_length": 32000,
                    "pricing": {"prompt": prompt, "completion": "0"},
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}}

        first = "vendor/alpha:free"
        second = "vendor/beta:free"
        paid = "vendor/paid:free"
        dataset = {"data": [item(first, "Alpha Text"), item(second, "Beta Text"), item(paid, "Paid Text", "1")]}
        win = self.window()
        page = win._build_settings_page()
        win.pages["settings"] = page
        win.stack.addWidget(page)
        win._set_page("settings")
        panel = win.model_pool_panel
        page.ensureWidgetVisible(panel)
        APP.processEvents()
        self.assertEqual(panel.catalog.rowCount(), 0)
        self.assertEqual(panel.pool.rowCount(), 0)
        scan = model_catalog.scan_available_models
        fetcher = lambda: dataset

        def ids(table):
            return [table.item(row, 0).text() for row in range(table.rowCount())]

        def click(button):
            QTest.mouseClick(button, Qt.LeftButton)
            APP.processEvents()

        def finish():
            DeferredScan.instances[-1].finish()
            APP.processEvents()

        with (patch.object(ui_main, "Worker", DeferredScan),
              patch.object(model_catalog, "scan_available_models", lambda **kw: scan(fetcher, **kw)),
              patch.object(model_catalog.model_health, "probe_model", return_value={"ok": True}) as probe):
            with patch.object(storage, "get_openrouter_api_key", side_effect=AssertionError("Catalog read must not load a key")):
                click(panel.scan)
                win._on_labs_model_scan()
                self.assertEqual(len(DeferredScan.instances), 1)
                self.assertFalse(panel.scan.isEnabled())
                self.assertFalse(win.btn_labs_model_scan.isEnabled())
                finish()
            self.assertTrue(panel.scan.isEnabled())
            self.assertEqual(ids(panel.catalog), [first, second])
            self.assertEqual(panel.pool.rowCount(), 0)
            self.assertEqual(panel.catalog.item(0, 1).text(), "Not tested")
            self.assertEqual(ui_main.budget.FREE_MODELS, {})
            probe.assert_not_called()
            panel.search.setText("beta")
            self.assertEqual(ids(panel.catalog), [second])
            panel.search.clear()
            panel.catalog.selectRow(0)
            click(panel.add)
            self.assertEqual(ids(panel.pool), [first])
            self.assertTrue(panel.pool.isVisible())
            self.assertEqual(panel.pool.item(0, 2).text(), "Enabled")
            self.assertFalse(panel.use.isEnabled())
            self.assertEqual(ui_main.budget.FREE_MODELS, {})
            probe.assert_not_called()
            click(panel.toggle)
            self.assertEqual(panel.pool.item(0, 2).text(), "Disabled")
            self.assertTrue(panel.toggle.isEnabled())
            self.assertFalse(panel.verify.isEnabled())

            # Build a fresh Settings page from the persisted store, not the first widget.
            reopened = self.window()
            second_page = reopened._build_settings_page()
            reopened.pages["settings"] = second_page
            reopened.stack.addWidget(second_page)
            reopened._set_page("settings")
            panel = reopened.model_pool_panel
            panel.select_pool(first)
            second_page.ensureWidgetVisible(panel)
            APP.processEvents()
            self.assertEqual(ids(panel.pool), [first])
            self.assertEqual(panel.pool.item(0, 2).text(), "Disabled")
            self.assertEqual(panel.toggle.text(), "Enable")
            click(panel.toggle)
            self.assertEqual(panel.pool.item(0, 2).text(), "Enabled")
            self.assertTrue(panel.verify.isEnabled())
            probe.assert_not_called()
            with patch.object(ui_main.QMessageBox, "question", return_value=ui_main.QMessageBox.Cancel):
                click(panel.verify)
            self.assertEqual(len(DeferredScan.instances), 1)
            with patch.object(ui_main.QMessageBox, "question", return_value=ui_main.QMessageBox.Yes) as dialog:
                click(panel.verify)
            self.assertIn("one fixed", dialog.call_args.args[2])
            finish()
            probe.assert_called_once()
            self.assertEqual(panel.pool.item(0, 1).text(), "Compatible")
            self.assertTrue(panel.use.isEnabled())
            self.assertEqual(list(ui_main.budget.FREE_MODELS), [first])
            self.assertGreaterEqual(reopened.labs_model_role_combos["writer"].findData(first), 0)
            self.assertEqual(reopened.labs_model_role_combos["writer"].findData(second), -1)
            click(panel.use)
            self.assertEqual(storage.get_setting("openrouter_model"), first)

            # Network error is not misrepresented as an empty successful refresh.
            with patch.object(model_catalog, "scan_available_models", side_effect=OSError("offline fake error")):
                click(panel.scan)
                finish()
            self.assertIn("kept", panel.scan_status.text())
            self.assertEqual(ids(panel.catalog), [first, second])
            self.assertEqual(ids(panel.pool), [first])

            # Delisting keeps the chosen model removable without silently enabling another model.
            dataset["data"] = [item(second, "Beta Text")]
            click(panel.scan)
            finish()
            panel.select_pool(first)
            self.assertEqual(panel.pool.item(0, 1).text(), "No longer listed")
            self.assertIn("no longer listed", panel.scan_status.text())
            self.assertIn(first, panel.scan_status.toolTip())
            self.assertEqual(ui_main.budget.FREE_MODELS, {})
            self.assertTrue(panel.remove.isEnabled())
            click(panel.remove)
            self.assertEqual(panel.pool.rowCount(), 0)
            self.assertEqual(model_catalog.pool_rows(), [])
            self.assertEqual(ids(panel.catalog), [second])
            self.assertEqual(storage.get_setting("openrouter_model"), first)
            self.assertEqual(reopened.labs_model_role_combos["writer"].findData(first), -1)
            probe.assert_called_once()

    def test_replacing_openrouter_key_invalidates_old_pool_compatibility_in_pickers(self):
        from core import model_catalog
        from PySide6.QtTest import QTest
        mid = "vendor/scoped-fixture:free"
        model_catalog.scan_available_models(lambda: {"data": [
            {"id": mid, "context_length": 8000, "pricing": {"prompt": "0", "completion": "0"}}
        ]})
        model_catalog.set_pool_model(mid)
        model_catalog.verify_pool_model(mid, prober=lambda *_: {"ok": True})
        win = self.window()
        page = win._build_settings_page()
        win.pages["settings"] = page
        win.stack.addWidget(page)
        win._set_page("settings")
        panel = win.model_pool_panel
        panel.select_pool(mid)
        self.assertEqual(panel.pool.item(0, 1).text(), "Compatible")
        self.assertTrue(panel.use.isEnabled())
        win.txt_key.setText("offline-key-v2")
        save = next(button for button in page.findChildren(QPushButton) if button.text() == "Save")
        page.ensureWidgetVisible(save)
        APP.processEvents()
        QTest.mouseClick(save, Qt.LeftButton)
        APP.processEvents()
        self.assertEqual(panel.pool.item(0, 1).text(), "Not tested")
        self.assertEqual(panel.pool.item(0, 2).text(), "Enabled")
        self.assertFalse(panel.use.isEnabled())
        self.assertEqual(ui_main.budget.FREE_MODELS, {})
        self.assertEqual(win.labs_model_role_combos["writer"].findData(mid), -1)

    def test_empty_managed_pool_blocks_new_openrouter_work_without_worker_or_key(self):
        from core import model_catalog
        win = self.window()
        model_catalog.restore_model_pool()
        win.txt_question.setPlainText("Describe a reproducible experiment.")
        with patch.object(storage, "get_api_key", side_effect=AssertionError("No rejected run should read a key")):
            win.btn_crew_run.click()
        self.assertEqual(FakeCrewWorker.instances, [])
        self.assertIn("No runnable OpenRouter model", win.labs_setup.error.text())
        win._ai_busy = False
        with patch.object(win, "_creds", side_effect=AssertionError("No rejected chat should read a key")):
            self.assertFalse(win._send("chat", "Offline example", "Offline example"))
        self.assertIn("My pool", win.statusBar().currentMessage())

    def test_role_picker_scrolls_within_narrow_panel(self):
        from PySide6.QtTest import QTest
        win = self.window()
        win.resize(768, 500)
        win.labs_more_actions["roles"].trigger()
        APP.processEvents()
        QTest.qWait(50)
        self.assertEqual(win.labs_model_roles_scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(win.labs_model_roles_scroll.verticalScrollBar().maximum(), 0)

    def test_single_work_area_and_on_demand_navigation_at_three_viewports(self):
        from PySide6.QtTest import QTest

        win = self.window()
        for width, height in ((1500, 850), (1024, 760), (1620, 447)):
            with self.subTest(size=(width, height)):
                win.resize(width, height)
                APP.processEvents()
                win.labs_more_actions["setup"].trigger()
                self.assertEqual((win.width(), win.height()), (width, height))
                self.assertTrue(win.labs_setup_scroll.isVisible())
                self.assertFalse(win.labs_results_panel.isVisible())
                self.assertTrue(win.btn_crew_run.isVisible())
                self.assertFalse(win.btn_crew_stop.isVisible())
                self.assertFalse(win.labs_workspace_bar.isVisible())
                self.assertFalse(win.lbl_quota.isVisible())
                self.assertFalse(win.labs_tools.tabBar().isVisible())
                self.assertGreater(win.labs_setup_scroll.viewport().width(), width - 255)
                self.assertGreater(win.labs_setup_scroll.viewport().height(), height - 115)
                win.labs_more_actions["report"].trigger()
                self.assertFalse(win.labs_tools_host.isVisible())
                self.assertTrue(win.crew_rep_scroll.isVisible())
                self.assertFalse(win.btn_crew_run.isVisible())
                self.assertGreater(win.crew_rep_scroll.viewport().width(), width - 255)
                self.assertGreater(win.crew_rep_scroll.viewport().height(), height - 180)
                win.labs_more_actions["progress"].trigger()
                self.assertTrue(win.crew_timeline_scroll.isVisible())
                self.assertFalse(win.crew_rep_scroll.isVisible())

        QTest.mouseClick(win.btn_labs_more, Qt.LeftButton)
        QTest.qWait(140)
        self.assertTrue(win.labs_more_menu.isVisible())
        self.assertEqual(win.btn_labs_more.text(), "Advanced tools")
        actions = [a for a in win.labs_more_menu.actions() if not a.isSeparator()]
        self.assertTrue(all(a.menu() is None for a in actions))
        self.assertEqual(set(actions), set(win.labs_more_actions.values()))
        self.assertEqual(set(win.labs_more_actions), {
            "setup", "progress", "report", "authoring", "roles", "quality",
            "engine", "usage", "rerun", "agent"})
        usage = win.labs_more_actions["usage"]
        QTest.mouseClick(win.labs_more_menu, Qt.LeftButton,
                         pos=win.labs_more_menu.actionGeometry(usage).center())
        APP.processEvents()
        self.assertTrue(win.labs_usage_page.isVisible())
        routes = {"files": win.workspace_panel, "materials": win.workspace_panel.research_panel,
                  "runs": win.labs_runs_page, "usage": win.labs_usage_page}
        for key, widget in routes.items():
            with self.subTest(route=key):
                win._open_labs_destination(key)
                self.assertTrue(widget.isVisible())
                self.assertFalse(win.labs_results_panel.isVisible())
                self.assertFalse(win.labs_setup_scroll.isVisible())
        win.labs_more_actions["report"].trigger()
        win.labs_report_actions["artifacts"].trigger()
        self.assertTrue(win.crew_art_scroll.isVisible())
        self.assertFalse(win.crew_rep_scroll.isVisible())
        win.labs_report_actions["draft_tools"].trigger()
        self.assertTrue(win.btn_check_draft.isVisible())
        win.labs_more_actions["report"].trigger()
        self.assertTrue(win.crew_rep_scroll.isVisible())
        self.assertFalse(win.btn_check_draft.isVisible())

    def test_full_desktop_shell_at_short_height_keeps_global_navigation(self):
        from PySide6.QtTest import QTest
        with (patch.object(ui_main.MainWindow, "_start_background_work"),
              patch.object(ui_main.MainWindow, "load_news"),
              patch.object(ui_main, "enable_dark_title_bar")):
            win = ui_main.MainWindow()
            self.windows.append(win)
            win.show()
            win._set_page("crew")
            APP.processEvents()
            win.resize(1620, 447)
            APP.processEvents()
            # The first resize drains Qt's previous-page size constraint.
            win.resize(1620, 447)
            APP.processEvents()
            self.assertEqual((win.width(), win.height()), (1620, 447))
            self.assertFalse(hasattr(win, "workspace_header"))
            self.assertTrue(win.study_home.isVisible())
            self.assertFalse(win._project_nav.isVisible())
            self.assertFalse(win.labs_results_panel.isVisible())
            self.assertEqual(win.sidebar_scroll.width(), 192)
            # Home may fit without scrolling when discovery is collapsed. Verify
            # both the compact list and the genuinely overflowing expanded list.
            viewport = win.sidebar_scroll.viewport()
            for control in (win.btn_new_study, win.nav["crew"], win.btn_discover, win.nav["settings"]):
                win.sidebar_scroll.ensureWidgetVisible(control)
                APP.processEvents()
                self.assertTrue(control.isVisible())
                self.assertTrue(viewport.rect().contains(
                    control.rect().translated(control.mapTo(viewport, control.rect().topLeft()))))
            self.assertFalse(win.nav["papers"].isVisible())
            QTest.mouseClick(win.btn_discover, Qt.LeftButton)
            APP.processEvents()
            self.assertTrue(win.nav["papers"].isVisible())
            self.assertGreater(win.sidebar_scroll.verticalScrollBar().maximum(), 0)
            self.assertEqual(win.sidebar_scroll.horizontalScrollBar().maximum(), 0)
            settings = win.nav["settings"]
            win.sidebar_scroll.ensureWidgetVisible(settings)
            APP.processEvents()
            self.assertTrue(win.sidebar_scroll.viewport().rect().contains(
                settings.mapTo(win.sidebar_scroll.viewport(), settings.rect().center())))
            QTest.mouseClick(settings, Qt.LeftButton)
            self.assertFalse(hasattr(win, "workspace_header"))
            self.assertIs(win.stack.currentWidget(), win.pages["settings"])
            win.sidebar_scroll.ensureWidgetVisible(win.nav["crew"])
            APP.processEvents()
            QTest.mouseClick(win.nav["crew"], Qt.LeftButton)
            self.assertFalse(hasattr(win, "workspace_header"))
            self.assertIs(win.stack.currentWidget(), win.pages["crew"])

    def test_desktop_chrome_removed_and_all_discovery_reload_buttons_stay_local(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QFrame
        with (patch.object(ui_main.MainWindow, "_start_background_work"),
              patch.object(ui_main, "enable_dark_title_bar"),
              patch.object(ui_main.MainWindow, "load_news") as news_load,
              patch.object(ui_main.MainWindow, "load_trending") as trend_load,
              patch.object(ui_main.MainWindow, "load_papers") as paper_load):
            win = ui_main.MainWindow()
            self.windows.append(win)
            win._bench_loaded = True  # Suppress the first-open fetch only.
            win.resize(1450, 850)
            win.show()
            APP.processEvents()
            self.assertIsNone(win.findChild(QFrame, "workspaceHeader"))
            self.assertFalse(any(button.text() == "Refresh"
                                 for button in win.sidebar.findChildren(QPushButton)))
            for key, get_button, loader, args, kwargs in (
                ("news", lambda page: next(button for button in page.findChildren(QPushButton)
                                          if button.text() == "Refresh"), news_load, (True,), {"selected_only": True}),
                ("trend", lambda page: win.btn_trend_refresh, trend_load, (True,), {}),
                ("papers", lambda page: win.b_load, paper_load, (True,), {}),
            ):
                with self.subTest(page=key):
                    QTest.mouseClick(win.nav[key], Qt.LeftButton)
                    APP.processEvents()
                    loader.reset_mock()
                    button = get_button(win.pages[key])
                    self.assertTrue(button.isVisible())
                    QTest.mouseClick(button, Qt.LeftButton)
                    loader.assert_called_once_with(*args, **kwargs)
            bench = win.pages["bench"]
            with patch.object(bench, "refresh") as bench_reload:
                QTest.mouseClick(win.nav["bench"], Qt.LeftButton)
                APP.processEvents()
                self.assertTrue(bench.refresh_button.isVisible())
                QTest.mouseClick(bench.refresh_button, Qt.LeftButton)
                bench_reload.assert_called_once_with(force=True)

    def test_settings_redesign_keeps_controls_and_persists_values(self):
        win = self.window()
        page = win._build_settings_page()
        self.assertIsInstance(page, QScrollArea)
        page.resize(1100, 800)
        page.show()
        APP.processEvents()
        self.assertEqual(page.widget().objectName(), "settingsPage")
        self.assertGreaterEqual(page.widget().width(), page.viewport().width() - 1)
        self.assertEqual(win.cbo_provider.currentData(), "openrouter")
        for name in ("txt_key", "txt_model", "txt_custom_base", "txt_custom_key",
                     "txt_custom_model", "txt_custom_context", "txt_custom_output",
                     "txt_gh", "txt_aa", "chk_model_refresh", "btn_model_refresh",
                     "txt_probe", "btn_probe", "lbl_models", "lbl_probe", "lbl_saved"):
            self.assertTrue(hasattr(win, name), name)

        win.txt_key.setText("offline-updated-key")
        storage.set_setting("openrouter_model", "kept/provider-model:free")
        self.assertTrue(win.txt_model.isReadOnly())
        win.txt_gh.setText("offline-github-token")
        win.txt_aa.setText("offline-leaderboard-key")
        win.lbl_model = QLabel()
        save = next(button for button in page.findChildren(QPushButton)
                    if button.text() == "Save")
        save.click()
        self.assertEqual(storage.get_openrouter_api_key(), "offline-updated-key")
        self.assertEqual(storage.get_setting("openrouter_model"), "kept/provider-model:free")
        self.assertEqual(storage.get_github_token(), "offline-github-token")
        self.assertEqual(storage.get_aa_key(), "offline-leaderboard-key")
        self.assertEqual(win.lbl_saved.text(), "Saved!")
        page.close()
        page.deleteLater()

    def test_sandbox_settings_off_survives_reopening_labs_and_keeps_research_available(self):
        from core import experiment_settings as S
        win = self.window()
        page = win._build_settings_page()
        self.assertTrue(win.chk_labs_sandbox.isChecked())
        self.assertTrue(win.btn_start_experiment.isEnabled())
        self.assertEqual(win.cbo_sandbox_profile.currentData(), "stdlib")
        self.assertEqual(win.cbo_sandbox_runtime.currentData(), S.defaults().runtime)
        self.assertNotIn("wsl", [win.cbo_sandbox_runtime.itemData(i)
                                  for i in range(win.cbo_sandbox_runtime.count())])
        win.chk_labs_sandbox.setChecked(False)
        win.cbo_sandbox_profile.setCurrentIndex(win.cbo_sandbox_profile.findData("ml-cpu"))
        win.btn_save_sandbox.click()
        self.assertIn("Saved", win.lbl_sandbox_settings.text())
        self.assertFalse(S.read().enabled)
        self.assertEqual(S.read().profile, "ml-cpu")
        self.assertTrue(win.labs_utility_pages["experiments"][0].isEnabled())
        self.assertFalse(win.btn_start_experiment.isEnabled())
        self.assertFalse(win.btn_regression_batch.isEnabled())
        page.deleteLater()
        reopened = self.window()
        second_page = reopened._build_settings_page()
        self.assertFalse(reopened.chk_labs_sandbox.isChecked())
        self.assertEqual(reopened.cbo_sandbox_profile.currentData(), "ml-cpu")
        self.assertFalse(reopened.btn_start_experiment.isEnabled())
        reopened.txt_question.setPlainText("Compare evidence about urban warming.")
        with patch.object(reopened, "_openrouter_pool_empty", return_value=False):
            reopened.btn_crew_run.click()
        worker = FakeCrewWorker.instances[-1]
        self.assertFalse(worker.options["allow_run"])
        self.assertFalse(worker.options["run_experiments"])
        worker.running = False
        second_page.deleteLater()

    def test_sandbox_settings_selection_used_by_actual_labs_button(self):
        from core import experiment_ui as U, experiment_settings as S
        win = self.window()
        with patch.object(S.shutil, "which", return_value="docker-executable"):
            page = win._build_settings_page()
        win.cbo_sandbox_runtime.setCurrentIndex(win.cbo_sandbox_runtime.findData("docker"))
        win.cbo_sandbox_profile.setCurrentIndex(win.cbo_sandbox_profile.findData("ml-cpu"))
        win.btn_save_sandbox.click()
        seen = []
        def display(dialog):
            seen.append(dialog.preferences)
            self.assertFalse(hasattr(dialog, "profile"))
            self.assertIsNone(dialog.request)
        with patch.object(U.ExperimentDialog, "exec", display):
            win._labs_show_experiments()
            self.assertIs(win.labs_tools.currentWidget(), win.labs_utility_stack)
            self.assertEqual(win.lbl_labs_tool_page.text(), "Experiments")
            win.btn_start_experiment.click()
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0].profile, seen[0].runtime), ("ml-cpu", "docker"))
        page.deleteLater()

    def test_advanced_actions_stay_inline_and_pointer_focus_is_quiet(self):
        from PySide6.QtTest import QTest
        from PySide6.QtGui import QColor

        win = self.window()
        win.resize(1024, 576)
        a = win.authoring_panel
        engine = win.orchestra_panel
        quality = win.quality_panel
        for page, rows in (
            ("authoring", [(a.prepare_btn, a.compile_btn, a.cancel_btn),
                           (a.export_btn, a.public_btn, a.approve_btn)]),
            ("experiments", [(win.btn_start_experiment, win.btn_regression_batch, win.btn_new_experiment)]),
            ("engine", [(engine.setup, engine.check, engine.stop, engine.open_artifact, win.btn_run_optional_engine)]),
            ("quality", [(quality.compare, quality.review, quality.share, quality.export,
                          quality.open_packet, quality.note, quality.stop)]),
        ):
            win._open_labs_destination(page)
            APP.processEvents()
            for row in rows:
                with self.subTest(page=page, first=row[0].text()):
                    self.assertEqual(len({b.mapTo(win, b.rect().center()).y() for b in row}), 1)
                    for b in row:
                        self.assertTrue(b.isVisible())
                        self.assertGreaterEqual(b.width(), b.minimumSizeHint().width())
                        self.assertLessEqual(b.geometry().right(), b.parentWidget().width())
        button = win.quality_panel.compare
        button.blockSignals(True)
        QTest.mouseClick(button, Qt.LeftButton)
        APP.processEvents()
        def edge():
            img = button.grab().toImage()
            return img.pixelColor(0, img.height() // 2)
        focus = QColor(ui_design.SLATE["focus"])
        self.assertNotEqual(edge(), focus)
        win.quality_panel.path.setFocus()
        button.setFocus(Qt.TabFocusReason)
        APP.processEvents()
        self.assertEqual(edge(), focus)
        QTest.mouseClick(button, Qt.LeftButton)
        APP.processEvents()
        self.assertNotEqual(edge(), focus)

    def test_tool_pages_scroll_and_full_controls_remain_reachable_in_short_viewports(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        win = self.window(development=True)
        controls = {
            "Export and formatting": (win.authoring_panel.venue, win.authoring_panel.plot_btn,
                                      win.authoring_panel.compile_btn, win.authoring_panel.grant_btn),
            "Experimental engine": (win.orchestra_panel.engine, win.orchestra_panel.setup,
                                    win.btn_run_optional_engine),
            "Writing evaluation": (win.quality_panel.load, win.quality_panel.compare, win.quality_panel.note),
            "Benchmark": (win.pipeline_benchmark_panel.case, win.pipeline_benchmark_panel.start,
                          win.pipeline_benchmark_panel.load),
            "Models and roles": (win.cbo_labs_model_scan_hours, win.btn_labs_model_scan),
            "Experiments": (win.btn_start_experiment, win.btn_regression_batch, win.btn_new_experiment),
        }
        for width, height in ((1500, 850), (1024, 760), (1620, 447)):
            win.resize(width, height)
            APP.processEvents()
            self.assertEqual((win.width(), win.height()), (width, height))
            for label, widgets in controls.items():
                with self.subTest(viewport=(width,height), tool=label):
                    key = next(key for key, (_, title) in win.labs_utility_pages.items() if label == title)
                    win._open_labs_destination(key)
                    APP.processEvents()
                    scroll = win.labs_utility_stack.currentWidget()
                    self.assertIsInstance(scroll, QScrollArea)
                    body = scroll.widget()
                    self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                    self.assertLessEqual(body.width(), scroll.viewport().width())
                    for widget in widgets:
                        self.assertGreaterEqual(widget.height(), 34, widget.objectName())
                        origin = widget.mapTo(body, QPoint(0, 0))
                        self.assertGreaterEqual(origin.x(), 0)
                        self.assertLessEqual(origin.x() + widget.width(), body.width())
                        scroll.ensureWidgetVisible(widget, 0, 0)
                        APP.processEvents()
                        center = widget.mapTo(scroll.viewport(), widget.rect().center())
                        self.assertTrue(scroll.viewport().rect().contains(center), label)
        win.labs_more_actions["authoring"].trigger()
        panel = win.authoring_panel
        APP.processEvents()
        self.assertGreater(panel.verticalScrollBar().maximum(), 0)
        panel.ensureWidgetVisible(panel.prepare_btn, 0, 2)
        APP.processEvents()
        self.assertTrue(panel.viewport().rect().contains(panel.prepare_btn.mapTo(panel.viewport(), QPoint(1, 1))))
        self.assertTrue(panel.viewport().rect().contains(panel.prepare_btn.mapTo(panel.viewport(),
                                                                                 panel.prepare_btn.rect().bottomRight())))
        QTest.mouseClick(panel.prepare_btn, Qt.LeftButton)
        self.assertIn("runtime_not_prepared", panel.status.toPlainText())
        # UI busy contract only; no compile/container job is started.
        panel.set_busy(True)
        self.assertFalse(panel.compile_btn.isEnabled())
        self.assertTrue(panel.cancel_btn.isEnabled())
        panel.ensureWidgetVisible(panel.cancel_btn, 0, 2)
        APP.processEvents()
        QTest.mouseClick(panel.cancel_btn, Qt.LeftButton)
        self.assertTrue(win._authoring.stop_flag["stop"])
        panel.set_busy(False)

    def test_fixed_batch_has_separate_labs_tools_action(self):
        from core import experiment_batch_ui as U
        win = self.window()
        seen = []
        def display(dialog):
            seen.append(dialog.jobs_root.name)
            self.assertIsNone(dialog.plan)
        with patch.object(U.RegressionBatchDialog, "exec", display):
            win._labs_show_experiments()
            win.btn_regression_batch.click()
        self.assertEqual(seen, ["approved-batches"])
        self.assertIsNone(win._isolated_experiment_dialog)

    def test_legacy_experiment_project_and_resume_do_not_consume_provider(self):
        from core.crew_protocol import WORKFLOW_VERSION
        win = self.window()
        win.workspace_panel.research_panel.project = {"mode": "new_experiment", "question": "Saved requirements"}
        legacy = {"schema": 1, "status": "running", "workflow_version": WORKFLOW_VERSION,
                  "options": {"run_experiments": True}}
        with patch.object(storage, "get_api_key", side_effect=AssertionError("No provider access")), \
             patch.object(ui_main.QMessageBox, "information") as notice, \
             patch.object(win, "_labs_resume_metadata", return_value=legacy):
            win._on_crew_start(experiment=True)
            self.assertIn("remain in Materials", notice.call_args.args[2])
            self.assertIn("old generate-and-run", win._labs_resume_blocker(self.base, legacy))
            win._on_crew_start(resume_from=self.base)
        self.assertEqual(FakeCrewWorker.instances, [])
        self.assertEqual(win.workspace_panel.research_panel.project["question"], "Saved requirements")

    def test_usage_summary_stays_neutral_and_readable_when_low(self):
        win = self.window()
        with patch.object(ui_main.budget.BUDGET, "snapshot", return_value={
                "calls": 970, "day_used": 970, "cap": 1000,
                "day_remaining": 30, "crew_remaining": 20, "chat_reserve": 10,
                "by_model": {}, "save_failed": False}):
            win._render_quota_bar()
        self.assertEqual(win.lbl_quota.objectName(), "usageSummary")
        self.assertIn("LOW", win.lbl_quota.text())
        self.assertEqual(win.lbl_quota.styleSheet(), "")

    def test_sidebar_redesign_keeps_every_navigation_destination(self):
        win = self.window()
        sidebar = win._build_sidebar()
        self.assertEqual(set(win.nav), {key for key, _label in ui_main.NAV_ITEMS})
        self.assertEqual(sidebar.width(), 192)
        self.assertEqual(win.btn_discover.text(), "Discover")
        self.assertTrue(win.btn_discover.isCheckable())
        self.assertEqual(
            {label.text() for label in sidebar.findChildren(QLabel)
             if label.objectName() == "navGroup"},
            {"CURRENT PROJECT"},
        )

    def test_codex_style_sidebar_compact_hide_reveal_and_studio_shortcuts(self):
        with (patch.object(ui_main.MainWindow, "_start_background_work"),
              patch.object(ui_main, "enable_dark_title_bar")):
            win = ui_main.MainWindow()
            self.windows.append(win)
            win.resize(1280, 760)
            win.show()
            APP.processEvents()

            # Default expanded mode on light theme (non-dark title bar)
            self.assertEqual(win._sidebar_mode, "expanded")
            self.assertTrue(win.sidebar_scroll.isVisible())
            self.assertFalse(win.sidebar_reveal_rail.isVisible())
            self.assertEqual(win.sidebar_scroll.width(), 192)

            brand = win._sidebar_brand_lbl
            self.assertGreaterEqual(brand.width(), brand.fontMetrics().horizontalAdvance(brand.text()))

            # Compact mode (icon rail)
            win.btn_sidebar_compact.click()
            APP.processEvents()
            self.assertEqual(win._sidebar_mode, "compact")
            self.assertEqual(win.sidebar_scroll.width(), 56)
            self.assertEqual(win.nav["crew"].text(), "")
            self.assertTrue(win._sidebar_quick_box.isVisible())
            for name in ("projects", "runs", "files"):
                shortcut = win._sidebar_quick_buttons[name]
                self.assertTrue(shortcut.isVisible())
                self.assertEqual(shortcut.text(), "")
                self.assertTrue(shortcut.accessibleName() and shortcut.toolTip())

            # Expand back
            win.btn_sidebar_compact.click()
            APP.processEvents()
            self.assertEqual(win._sidebar_mode, "expanded")
            self.assertTrue(win._sidebar_quick_box.isVisible())
            self.assertNotEqual(win.nav["crew"].text(), "")

            # Hide sidebar -> reveal rail appears
            win.btn_sidebar_hide.click()
            APP.processEvents()
            self.assertEqual(win._sidebar_mode, "hidden")
            self.assertFalse(win.sidebar_scroll.isVisible())
            self.assertTrue(win.sidebar_reveal_rail.isVisible())

            # Reveal sidebar
            win.btn_sidebar_reveal.click()
            APP.processEvents()
            self.assertEqual(win._sidebar_mode, "expanded")
            self.assertTrue(win.sidebar_scroll.isVisible())
            self.assertFalse(win.sidebar_reveal_rail.isVisible())

            # Everyday tools are direct, experimental tools live in Advanced tools.
            win.study_home.routes[3].click()
            APP.processEvents()
            self.assertIs(win.stack.currentWidget(), win.pages["crew"])
            self.assertIs(win.labs_tools.currentWidget(), win.labs_studio_panel)
            self.assertEqual(win.labs_studio_panel.tabs.currentIndex(), 0)

            self.assertFalse(win.nav["news"].isVisible())
            win.btn_discover.click()
            self.assertTrue(win.nav["news"].isVisible())
            self.assertNotIn("agent", win._sidebar_quick_buttons)
            win.labs_more_actions["agent"].trigger()
            APP.processEvents()
            self.assertEqual(win.labs_studio_panel.tabs.currentIndex(), 3)

            win._sidebar_quick_buttons["files"].click()
            APP.processEvents()
            self.assertIs(win.labs_tools.currentWidget(), win.workspace_panel)
            self.assertTrue(win._sidebar_quick_buttons["files"].isChecked())
            win._sidebar_quick_buttons["projects"].click()
            APP.processEvents()
            self.assertIs(win.labs_tools.currentWidget(), win.labs_projects_panel)

    def test_guide_uses_context_and_only_navigates_on_request(self):
        from PySide6.QtTest import QTest
        with (patch.object(ui_main.MainWindow, "_start_background_work"),
              patch.object(ui_main, "enable_dark_title_bar"),
              patch.object(ui_main.MainWindow, "_on_crew_start") as start):
            win = ui_main.MainWindow()
            self.windows.append(win)
            win.show()
            win.activateWindow()
            win._set_page("crew")
            APP.processEvents()
            win.labs_more_actions["setup"].trigger()
            win.txt_question.setPlainText("Compare the measured delays.")
            QTest.keyClick(win, Qt.Key_F1)
            APP.processEvents()
            guide = win.labs_guide
            self.assertTrue(guide.isVisible())
            self.assertEqual(guide.topic.count(), 11)
            guide.topic.setCurrentRow(8)
            self.assertEqual(guide.title.text(), "Quick guide")
            self.assertIn("Write from results", guide.lines[0].text())
            self.assertEqual(win.labs_setup.choices.checkedId(), 0)
            guide.go.click()
            self.assertEqual(win.labs_setup.choices.checkedId(), 1)
            win.btn_sidebar_guide.click()
            self.assertEqual(guide.topic.currentRow(), 8)
            guide.topic.setCurrentRow(7)
            guide.go.click()
            self.assertEqual(win.txt_question.toPlainText(), "Compare the measured delays.")
            win._open_labs_studio_tab(0)
            win.btn_sidebar_guide.click()
            self.assertEqual(guide.topic.currentRow(), 5)
            guide.topic.setCurrentRow(4)
            guide.go.click()
            self.assertEqual(win.labs_studio_panel.tabs.currentIndex(), 1)
            for key, index, topic in (("agent", 3, "Draft related work"), ("rerun", 2, "Repeat part of a run")):
                win.labs_more_actions[key].trigger()
                win.btn_sidebar_guide.click()
                self.assertEqual(guide.topic.currentItem().text(), topic)
                guide.go.click()
                self.assertEqual(win.labs_studio_panel.tabs.currentIndex(), index)
                self.assertIsNone(win.labs_studio_panel.tasks.worker)
            start.assert_not_called()

    def test_question_stays_inside_narrow_setup_viewport(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        win = self.window()
        text = "Compare research methods. " * 50
        win.txt_question.setPlainText(text)
        for advanced in (False, True):
            win.labs_setup.limits_toggle.setChecked(advanced)
            win.labs_setup._toggle_limits(advanced)
            win.resize(768, 500)
            APP.processEvents()
            QTest.qWait(50)
            position = win.txt_question.mapTo(win.labs_setup_scroll.viewport(), QPoint())
            self.assertLessEqual(position.x() + win.txt_question.width(), win.labs_setup_scroll.viewport().width())
            self.assertEqual(win.txt_question.toPlainText(), text)
            self.assertEqual(win.txt_question.horizontalScrollBar().maximum(), 0)

    def test_old_workflow_checkpoint_is_open_only(self):
        run = self.saved_run("run-old-workflow", {
            "schema": 1, "status": "paused", "workflow_version": PROTOCOL.WORKFLOW_VERSION - 1})
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertEqual(win.cbo_labs_runs.currentData(), str(run))
        self.assertFalse(win.btn_labs_resume.isEnabled())
        self.assertTrue(win.btn_labs_open_run.isEnabled())
        win.btn_labs_open_run.click()
        self.assertIn("Existing evidence only.", win._crew_report)
        self.assertEqual(FakeCrewWorker.instances, [])

    def test_old_resume_metadata_cannot_enable_stale_execution(self):
        # The small metadata file is authoritative in the UI; an incompatible
        # version must not fall back to an apparently current paused checkpoint.
        run = self.saved_run("run-old-resume-metadata", {"schema": 1, "status": "paused"})
        (run / "context" / "resume.json").write_text(json.dumps({
            "schema": 1, "status": "paused", "workflow_version": PROTOCOL.WORKFLOW_VERSION - 1,
            "question": "Old protocol state.", "task_kind": "survey"}), encoding="utf-8")
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertFalse(win.btn_labs_resume.isEnabled())
        self.assertTrue(win.btn_labs_open_run.isEnabled())
        self.assertEqual(FakeCrewWorker.instances, [])

    def test_evidence_first_profile_enables_deep_writer_but_not_execution(self):
        win = self.window()
        win.txt_question.setPlainText("A source-grounded scientific article")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertTrue(worker.options["article_quality"])
        self.assertTrue(worker.options["deep_report"])
        self.assertFalse(worker.options["allow_run"])

    def test_limits_scroll_at_short_height_and_setup_state_survives_navigation(self):
        from PySide6.QtTest import QTest
        win = self.window()
        win.resize(1024, 447)
        APP.processEvents()
        win.txt_question.setPlainText("Keep this research question while browsing files.")
        self.assertFalse(win.labs_setup.limits.isVisible())
        QTest.mouseClick(win.labs_setup.limits_toggle, Qt.LeftButton)
        APP.processEvents()
        self.assertTrue(win.labs_setup.limits.isVisible())
        self.assertGreater(win.labs_setup_scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(win.labs_setup_scroll.horizontalScrollBar().maximum(), 0)
        win.labs_setup_scroll.ensureWidgetVisible(win.labs_setup.requests)
        win._open_labs_destination("files")
        self.assertTrue(win.labs_workspace_bar.isVisible())
        self.assertFalse(win.labs_setup_scroll.isVisible())
        win.labs_more_actions["setup"].trigger()
        self.assertTrue(win.labs_setup.limits.isVisible())
        self.assertTrue(win.sidebar.isVisible())
        self.assertEqual(win.txt_question.toPlainText(), "Keep this research question while browsing files.")

    def test_only_files_splitter_persists_and_old_focus_does_not_change_default(self):
        win = self.window()
        legacy = {"labs_focus_results": True, "labs_panel_sizes": [320, 800],
                  "labs_panel_sizes_compact": [400, 100], "labs_progress_sizes": [200, 400, 240]}
        storage.set_settings(legacy)
        win._open_labs_destination("files")
        splitter = win.workspace_panel.splitter
        splitter.setSizes([220, 340])
        splitter.splitterMoved.emit(220, 1)
        win._flush_labs_layout()
        self.assertEqual(storage.get_setting("labs_file_sizes"), splitter.sizes())
        restored = self.window()
        self.assertTrue(restored.labs_setup_scroll.isVisible())
        self.assertFalse(restored.labs_results_panel.isVisible())
        self.assertTrue(restored.sidebar.isVisible())
        self.assertEqual({key: storage.get_setting(key) for key in legacy}, legacy)

    def test_invalid_layout_settings_and_existing_choices(self):
        storage.set_setting("labs_panel_sizes", [False, "wide"])
        storage.set_setting("labs_progress_sizes", [0, -2, 500])
        storage.set_setting("crew_context_chars", "bad")
        storage.set_setting("crew_article_words", 20000)
        storage.set_setting("crew_gates", True)
        storage.set_setting("crew_deep", True)
        win = self.window()
        self.assertEqual(win.labs_setup.words.currentData(), 3000)
        self.assertEqual(win.labs_setup.requests.value(), 80)
        self.assertFalse(hasattr(win, "chk_deep"))
        self.assertTrue(win.labs_setup_scroll.isVisible())
        self.assertFalse(win.labs_results_panel.isVisible())

    def test_long_run_keeps_execution_opt_in_and_forwards_options(self):
        win = self.window()
        self.assertEqual(win.labs_setup.words.currentData(), 3000)
        self.assertEqual(win.labs_setup.requests.value(), 80)
        win.labs_setup.words.setCurrentIndex(win.labs_setup.words.findData(6000))
        win.labs_setup.requests.setValue(120)
        win.txt_question.setPlainText("Compare evidence for long-document attention.")
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertTrue(worker.running)
        self.assertTrue(worker.options["long_run"])
        self.assertTrue(worker.options["deep_report"])
        self.assertEqual(worker.options["article_words"], 6000)
        self.assertEqual(worker.options["section_words"], 800)
        self.assertEqual(worker.options["context_chars"], 180000)
        self.assertEqual(worker.options["max_requests"], 120)
        self.assertEqual(worker.options["power_step_timeout"], 180)
        self.assertEqual(worker.options["max_run_seconds"], 1200)
        self.assertEqual(worker.options["max_tokens"], 1000000)
        self.assertFalse(worker.options["allow_run"])
        self.assertFalse(worker.options["run_experiments"])
        self.assertIsNone(worker.options["resume_from"])
        self.assertFalse(win.btn_ws_open.isEnabled())
        win._open_labs_destination("files")
        self.assertTrue(win.btn_crew_stop.isVisible())
        self.assertFalse(win.labs_results_panel.isVisible())
        win._on_gate({"stage": "literature", "summary": "Evidence summary. " * 100,
                      "items": ["Review candidate source. " * 5] * 12})
        APP.processEvents()
        self.assertTrue(win.gate_panel.isVisible())
        self.assertTrue(win.btn_gate_ok.isVisible())
        self.assertLess(win.gate_panel.height(), 250)
        win.labs_more_actions["usage"].trigger()
        self.assertEqual(win.btn_labs_review.text(), "Review required")
        win.btn_labs_review.click()
        self.assertTrue(win.btn_gate_ok.isVisible())
        win.btn_gate_ok.click()
        self.assertTrue(worker.decision)
        self.assertFalse(win.gate_panel.isVisible())
        win.btn_crew_stop.click()
        self.assertTrue(worker.stop_flag["stop"])

    def test_worker_constructor_matches_ui_option_contract(self):
        # Construct the real worker, but never start its QThread or research code.
        from core.workers import CrewWorker
        worker = CrewWorker("Offline question", "offline-test-key", {},
                             long_run=True, article_words=12000, section_words=1800,
                             context_chars=180000, max_requests=250,
                             power_step_timeout=900, allow_run=False,
                             role_models={"writer": ["nvidia/nemotron-3.5-super-vl:free"]},
                             resume_from="offline-run")
        self.assertEqual(worker.args["section_words"], 1800)
        self.assertEqual(worker.args["article_words"], 12000)
        self.assertEqual(worker.args["role_models"], {"writer": ["nvidia/nemotron-3.5-super-vl:free"]})
        self.assertFalse(worker.args["allow_run"])
        self.assertTrue(worker.args["semi_autonomous"])
        self.assertIsNotNone(worker.args["gate"])
        self.assertEqual(worker.resume_from, "offline-run")
        self.assertFalse(worker.isRunning())
        worker.deleteLater()

    def test_pdf_export_caption_and_proposed_name_use_current_report_readiness(self):
        run = self.saved_run("run-20261029-160000", {"schema": 1, "status": "needs_review"})
        win = self.window()
        win._refresh_labs_runs()
        win._open_labs_run()
        report = win._crew_report
        ready = run / "readiness.json"
        receipt = {"schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION,
                   "state": "reviewed_draft", "report_sha256": PROTOCOL.digest(report),
                   "publication_ready": False}
        for label, value, expected, tip in (
                ("verified", receipt, "Export PDF", "not approve"),
                ("needs_review", {**receipt, "state": "needs_review"}, "Export draft PDF", "still needs review"),
                ("stale", {**receipt, "report_sha256": PROTOCOL.digest(report + "changed")},
                 "Export draft PDF", "different report version"),
                ("missing", None, "Export draft PDF", "No current review could be verified"),
                ("malformed", "[false]", "Export draft PDF", "No current review could be verified"),
                ("old workflow", {**receipt, "workflow_version": 0},
                 "Export draft PDF", "No current review could be verified")):
            with self.subTest(label=label):
                if value is None:
                    ready.unlink(missing_ok=True)
                else:
                    ready.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
                # Recheck the caption even if the Markdown render is cached.
                win._render_crew_report()
                self.assertEqual(win.btn_crew_pdf.text(), expected)
                self.assertIn(tip, win.btn_crew_pdf.toolTip())
                with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=("", "")) as dialog, \
                        patch.object(ui_main, "report_to_pdf") as render:
                    win.btn_crew_pdf.click()
                _, title, default, _ = dialog.call_args.args
                self.assertEqual(title, "Export report PDF" if label == "verified" else expected)
                self.assertEqual(Path(default).name.endswith("-draft.pdf"), label != "verified")
                render.assert_not_called()

    def test_post_polish_revised_preview_and_both_exports_share_exact_version(self):
        run = self.saved_run("run-a", {"schema": 1, "status": "needs_review"})
        original = "# Original version\n\nConservative original explanation.\n"
        revised = "# Revised version\n\nDifferent selected text for export.\n"
        (run / "08_report.md").write_text(original, encoding="utf8")
        (run / "08_report_polished.md").write_text(revised, encoding="utf8")
        (run / "readiness.json").write_text(json.dumps({
            "schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION, "state": "reviewed_draft",
            "publication_ready": False, "report_sha256": PROTOCOL.digest(original)}), encoding="utf8")
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        self.assertEqual(win._crew_report, original)
        self.assertEqual(win.btn_crew_pdf.text(), "Export PDF")
        win._on_polish_done({"status": "ok", "report": revised, "requests": 2, "tokens": 12})
        self.assertEqual(win.cbo_report_version.currentData(), "revised")
        self.assertEqual(win._crew_report, revised)
        self.assertIn("different report version", win.lbl_report_version.text())
        self.assertIn("Revised version", win.crew_rep_scroll.toPlainText())
        target = self.base / "export.md"
        with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            win.btn_crew_markdown.click()
        self.assertEqual(target.read_text(encoding="utf8"), revised)
        target_pdf = self.base / "export.pdf"
        with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(target_pdf), "")), \
                patch.object(ui_main, "report_to_pdf", wraps=ui_main.report_to_pdf) as pdf:
            win.btn_crew_pdf.click()
        pdf.assert_called_once_with(revised, str(target_pdf))
        self.assertTrue(target_pdf.read_bytes().startswith(b"%PDF"))
        win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData("original"))
        self.assertEqual(win._crew_report, original)
        self.assertEqual(win.btn_crew_pdf.text(), "Export PDF")
        self.assertEqual((run / "08_report.md").read_text(encoding="utf8"), original)

    def test_open_new_run_clears_prior_progress_revision_and_readiness(self):
        run_a = self.saved_run("run-a", {"schema": 1, "status": "needs_review"})
        run_b = self.saved_run("run-b", {"schema": 1, "status": "needs_review"})
        (run_a / "08_report_polished.md").write_text("# Draft A revised\n", encoding="utf8")
        (run_b / "08_report.md").write_text("# Draft B\n", encoding="utf8")
        win = self.window()
        win._refresh_labs_runs()
        win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(run_a)))
        win.btn_labs_open_run.click()
        win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData("revised"))
        win._set_crew_run_status("success", "A old status")
        win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(run_b)))
        win.btn_labs_open_run.click()
        self.assertEqual(win._crew_run_dir, str(run_b))
        self.assertEqual(win._crew_report, "# Draft B\n")
        self.assertEqual(win.cbo_report_version.currentData(), "original")
        self.assertNotIn("A old status", win.lbl_crew_run_status.text())
        self.assertIn("needs review", win.lbl_crew_run_status.text())
        self.assertEqual(win.btn_crew_markdown.text(), "Export draft .md")

    def test_materials_blockers_stay_visible_and_point_to_next_step(self):
        win = self.window()
        win.labs_setup.radios["paper_from_existing_results"].click()
        win.txt_question.setPlainText("Explain the held-out fit.")
        panel = win.workspace_panel.research_panel
        win.btn_crew_run.click()
        self.assertIs(win.labs_tools.currentWidget(), panel)
        self.assertEqual(panel.steps.currentIndex(), 0)
        self.assertTrue(panel.feedback.isVisible())
        self.assertIn("Save a Write from results project", panel.feedback.text())
        panel.relative = "research/example.json"
        for exc, tab in ((ValueError("Validate research materials before starting"), 1),
                         (ValueError("Explicit observation approval is required"), 2),
                         (PermissionError("Artifact is not shared with this recipient"), 3)):
            with self.subTest(tab=tab), patch.object(panel, "start_options", side_effect=exc):
                win.btn_labs_setup.click()
                self.assertTrue(win.btn_crew_run.isVisible())
                win.btn_crew_run.click()
                self.assertEqual(panel.steps.currentIndex(), tab)
                self.assertIn(str(exc), panel.feedback.text())
                self.assertTrue(panel.feedback.isVisible())
        self.assertEqual(FakeCrewWorker.instances, [])

    def test_restore_selects_the_new_branch_and_both_lists_rediscover_it(self):
        import shutil
        from test_workspace_branch import _make_source
        from core.privacy_retention_ui import RetentionDialog
        source = self.base / "original"
        source.mkdir()
        original = _make_source(source)
        base = workspace.ensure_layout()
        copied = shutil.copytree(original, base / "runs/run-copy")
        win = self.window()
        win._refresh_labs_runs()
        win.txt_labs_runs_search.setText("run-copy")
        self.assertEqual(win.cbo_labs_runs.currentData(), str(copied))
        with patch.object(ui_main.QMessageBox, "question", return_value=ui_main.QMessageBox.Ok):
            win.btn_labs_restore.click()
        selected = win.cbo_labs_runs.currentData()
        self.assertTrue(Path(selected).name.startswith("branch-"))
        self.assertIn("Restored branch", win.lbl_labs_run.text())
        win._refresh_labs_runs()
        self.assertEqual(win.cbo_labs_runs.currentData(), selected)
        other = self.window()
        other._refresh_labs_runs()
        self.assertGreaterEqual(other.cbo_labs_runs.findData(selected), 0)
        dialog = RetentionDialog(workspace_base=base)
        self.assertGreaterEqual(dialog.run_selector.findData(selected), 0)
        dialog.close()
        self.assertEqual((original / "run.json").read_bytes(), (Path(selected) / "run.json").read_bytes())

    def test_read_only_polish_is_blocked_and_run_selection_resets_on_workspace_change(self):
        saved = self.saved_run("run-foreign", {"schema": 1, "status": "paused", "workspace_id": "other"})
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        self.assertTrue(win._crew_run_read_only)
        self.assertFalse(win.btn_polish.isEnabled())
        self.assertTrue(win.btn_check_draft.isEnabled())
        with patch.object(ui_main, "PolishWorker") as worker, patch.object(storage, "get_api_key") as key:
            win._on_polish_start()
            key.assert_not_called()
            worker.assert_not_called()
        self.assertFalse((saved / "context/provider.json").exists())
        fresh = self.saved_run("run-fresh", {"schema": 1, "status": "needs_review"})
        win._on_crew_done({"dir": str(fresh), "status": "needs_review", "execution_status": "complete"})
        self.assertFalse(win._crew_run_read_only)
        self.assertTrue(win.btn_polish.isEnabled())
        win._workspace_changed()
        self.assertFalse(win._crew_run_dir)
        self.assertFalse(win._report_versions)
        self.assertFalse(win.btn_polish.isEnabled())
        self.assertFalse(win.quality_panel.path.text())

    def test_polish_worker_rechecks_workspace_and_draft_before_creating_outputs(self):
        from core import crew_polish, crew_protocol
        run = self.saved_run("run-guard", {"schema": 1, "status": "paused"})
        report = run / "08_report.md"
        original = report.read_text(encoding="utf8")
        digest = crew_protocol.digest(original)
        results = []
        def execute(recipient="openrouter"):
            worker = ui_main.PolishWorker("Test draft", "offline", str(run), {"stop": False},
                                          expected_report_sha256=digest, expected_recipient=recipient)
            worker.done.connect(results.append)
            worker.run()
            return results[-1]

        with patch.object(crew_polish, "run_polish", return_value={"status": "ok"}) as polish:
            self.assertEqual(execute()["status"], "ok")
            guard = polish.call_args.kwargs["crew"].before_provider_dispatch
            guard()
            self.assertEqual(execute("changed")["status"], "error")
            report.write_text("Edited after confirmation", encoding="utf8")
            self.assertEqual(execute()["status"], "error")
            report.write_text(original, encoding="utf8")
            with patch.object(workspace, "active_base", return_value=self.base / "different"):
                with self.assertRaises(PermissionError):
                    guard()
                self.assertEqual(execute()["status"], "error")
            self.assertEqual(polish.call_count, 1)
        self.assertEqual({p.name for p in (run / "context").iterdir()}, {"checkpoint.json"})

    def test_local_check_has_no_model_key_or_network_and_polish_cancel_sets_worker_flag(self):
        run = self.saved_run("run-qc", {"schema": 1, "status": "needs_review"})
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        win.labs_report_actions["draft_tools"].trigger()
        self.assertTrue(win.btn_check_draft.isVisible())
        with patch.object(storage, "get_api_key", side_effect=AssertionError("No key lookup for a local check")):
            win.btn_check_draft.click()
            import time
            deadline = time.monotonic() + 5
            while win._workers and time.monotonic() < deadline:
                APP.processEvents(); time.sleep(.01)
            self.assertIn("0 model requests", win.lbl_qc.text())
            self.assertFalse(win._workers)
        class DummyPolish(QObject):
            step = Signal(object)
            done = Signal(object)
            finished = Signal()
            def __init__(self, question, key, path, flag, **options):
                super().__init__()
                self.args = {"stop_flag": flag}
                self.options = options
                self.running = False
            def start(self): self.running = True
            def isRunning(self): return self.running
        self.assertIn("academic English", win.btn_polish.toolTip())
        with patch.object(ui_main, "PolishWorker", DummyPolish), \
                patch.object(ui_main.QMessageBox, "question", return_value=ui_main.QMessageBox.Yes) as confirm:
            win.btn_polish.click()
        self.assertIn("academic English", confirm.call_args.args[2])
        worker = win._polish_worker
        self.assertTrue(win.btn_crew_stop.isEnabled())
        self.assertEqual(worker.options["max_rounds"], 1)
        win.btn_crew_stop.click()
        self.assertTrue(worker.args["stop_flag"]["stop"])
        worker.running = False
        worker.done.emit({"status": "cancelled", "requests": 1, "tokens": 123})
        self.assertIn("1 model requests", win.lbl_qc.text())
        self.assertIn("saved drafts are kept", win.lbl_qc.text())
        self.assertIs(win._polish_worker, worker)
        worker.finished.emit()
        self.assertIsNone(win._polish_worker)
        self.assertNotIn(worker, win._workers)

    def test_ai_polish_stops_before_reviewer_after_first_mocked_model_call(self):
        from core import crew_citations, crew_polish as P
        run = self.saved_run("run-qc-stop", {"schema": 1, "status": "needs_review"})
        original = (run / "08_report.md").read_text(encoding="utf8")
        flag = {"stop": False}
        class FakeCrew:
            results = {}
            def _write(self, name, value): (run / name).write_text(value, encoding="utf8")
            def _log(self, *args, **kwargs): pass
        def fake_first_request(*_args, **_kwargs):
            flag["stop"] = True
            return original + " Unreviewed change."
        finding = {"scope": "text", "line": 1, "severity": "high", "message": "Fixed test finding"}
        with patch.object(crew_citations, "audit", return_value={"unverified": [], "cited_unverified": []}), \
                patch.object(P, "ref_verify", return_value=([], "mock only")), \
                patch.object(P, "_english_findings", return_value=[finding]), \
                patch.object(P, "polish", side_effect=fake_first_request) as first, \
                patch.object(P, "review", side_effect=AssertionError("Cannot dispatch after stop")) as second:
            stale = P.run_polish("q", "fake", run, crew=FakeCrew(), expected_report_sha256="incorrect")
            self.assertEqual(stale["status"], "error")
            first.assert_not_called()
            result = P.run_polish("q", "fake", run, crew=FakeCrew(), stop=lambda: flag["stop"],
                                  expected_report_sha256=PROTOCOL.digest(original))
            first.assert_called_once()
            second.assert_not_called()
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["report"], original)
        self.assertEqual((run / "08_report.md").read_text(encoding="utf8"), original)

    def test_local_export_both_versions_without_polish_or_run_writes(self):
        import zipfile
        from core import crew_polish
        run = self.saved_run("run-local", None)
        (run / "08_report.md").write_text("# Original\n\nOne [1].", encoding="utf8")
        (run / "08_report_polished.md").write_text("# Revised\n\nTwo [2].", encoding="utf8")
        (run / "01_papers.json").write_text(json.dumps([{"title": "Paper A"}, {"title": "Paper B"}]))
        before = {p.name: p.read_bytes() for p in run.iterdir() if p.is_file()}
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        self.assertTrue(win._crew_run_read_only)
        with patch.object(crew_polish, "run_polish", side_effect=AssertionError("no AI")), \
                patch.object(ui_main.QMessageBox, "warning") as warning:
            for version, expected, missing in (("original", "Paper A", "Paper B"), ("revised", "Paper B", "Paper A")):
                win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData(version))
                for button, ext in ((win.btn_bib, ".bib"), (win.btn_ris, ".ris"), (win.btn_tex, ".zip")):
                    self.assertTrue(button.isEnabled())
                    target = self.base / (version + ext)
                    with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                        button.click()
                    warning.assert_not_called()
                    if ext == ".zip":
                        with zipfile.ZipFile(target) as archive:
                            self.assertIn(version.title(), archive.read("main.tex").decode())
                            data = archive.read("references.bib").decode()
                    else:
                        data = target.read_text(encoding="utf8")
                    self.assertIn(expected, data)
                    self.assertNotIn(missing, data)
        self.assertEqual(before, {p.name: p.read_bytes() for p in run.iterdir() if p.is_file()})

    def test_local_export_cancels_on_changed_selection_or_source(self):
        run = self.saved_run("run-local", None)
        (run / "08_report.md").write_text("One [1].")
        (run / "08_report_polished.md").write_text("Another [1].")
        papers = run / "01_papers.json"
        papers.write_text('[{"title":"One"}]')
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        output = self.base / "copy.ris"
        for change in (lambda: win.cbo_report_version.setCurrentIndex(1),
                       lambda: papers.write_text('[{"title":"Replacement"}]')):
            def choose(*args):
                change()
                return str(output), ""
            with patch.object(ui_main.QFileDialog, "getSaveFileName", side_effect=choose), \
                    patch.object(ui_main.QMessageBox, "warning") as warning:
                win.btn_ris.click()
                warning.assert_called_once()
            self.assertFalse(output.exists())

    def test_local_figures_require_consent_and_template_is_pinned(self):
        run = self.saved_run("run-figures", None)
        (run / "08_report.md").write_text("![Plot](plot.png)")
        (run / "plot.png").write_bytes(b"demo")
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        output = self.base / "copy.zip"
        box = ui_main.QMessageBox
        with patch.object(box, "exec", return_value=box.No), \
                patch.object(ui_main.QFileDialog, "getSaveFileName") as choose:
            win.btn_tex.click()
            choose.assert_not_called()
        def change_template(*_):
            win.cbo_latex_tpl.setCurrentIndex(win.cbo_latex_tpl.findData("iclr"))
            return str(output), ""
        with patch.object(box, "exec", return_value=box.Yes), \
                patch.object(ui_main.QFileDialog, "getSaveFileName", side_effect=change_template), \
                patch.object(box, "warning") as warning:
            win.btn_tex.click()
            warning.assert_called_once()
            self.assertIn("changed", warning.call_args.args[2])
        self.assertFalse(output.exists())
        with patch.object(box, "exec", return_value=box.Yes), \
                patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(output), "")):
            win.btn_tex.click()
        import zipfile
        with zipfile.ZipFile(output) as archive:
            self.assertIn("iclr2026_conference.sty", archive.namelist())
            self.assertEqual(sum(p.startswith("figures/") for p in archive.namelist()), 1)

    def test_reopen_formats_checks_version_and_rechecks_file_after_dialog(self):
        from core import crew_polish as P, crew_citations
        from core.crew import Crew
        run = self.saved_run("run-formats", {"schema": 1, "status": "needs_review"})
        report = "# Example\n\n## Abstract\n\nA reported finding [1]."
        (run / "08_report.md").write_text(report, encoding="utf8")
        (run / "08_report_polished.md").write_text("Other version", encoding="utf8")
        (run / "01_papers.json").write_text(json.dumps([{"title": "Demo source"}]), encoding="utf8")
        crew = Crew("Example", "offline", workspace_base=run.parent.parent, out_dir=run)
        with patch.object(crew_citations, "audit", return_value={"unverified": [], "cited_unverified": []}), \
                patch.object(P, "ref_verify", return_value=([], "offline")):
            P.run_polish("Example", "offline", run, crew=crew, max_rounds=0, template="iclr")
        win = self.window()
        win._refresh_labs_runs()
        win.btn_labs_open_run.click()
        buttons = (win.btn_bib, win.btn_ris, win.btn_tex)
        self.assertTrue(all(b.isEnabled() for b in buttons))
        win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData("revised"))
        self.assertFalse(win.btn_bib.isEnabled() or win.btn_ris.isEnabled())
        self.assertTrue(win.btn_tex.isEnabled())
        self.assertIn("revised draft locally", win.btn_tex.toolTip())
        self.assertTrue(win.chk_regenerate_formats.isHidden())
        win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData("original"))
        self.assertFalse(win.chk_regenerate_formats.isHidden())
        self.assertTrue(all(b.isEnabled() for b in buttons))
        package = self.base / "source.zip"
        with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(package), "")), \
                patch.object(ui_main.QMessageBox, "warning") as warning:
            win.btn_tex.click()
            warning.assert_not_called()
        self.assertTrue(package.is_file())
        target = self.base / "output.bib"
        def change_file(*args):
            (run / "09_bibliography.bib").write_bytes(b"changed")
            return str(target), ""
        with patch.object(ui_main.QFileDialog, "getSaveFileName", side_effect=change_file), \
                patch.object(ui_main.QMessageBox, "warning") as warning:
            win.btn_bib.click()
            warning.assert_called_once()
        self.assertFalse(target.exists())
        win.btn_labs_open_run.click()
        self.assertFalse(win.btn_bib.isEnabled())
        self.assertTrue(win.btn_ris.isEnabled())
        (Path(win._polish_result["latex_project"]) / "manifest.json").unlink()
        win.btn_labs_open_run.click()
        self.assertFalse(win.btn_tex.isEnabled())
        self.assertTrue(win.btn_ris.isEnabled())
        win.chk_regenerate_formats.click()
        self.assertTrue(all(b.isEnabled() and "locally" in b.toolTip() for b in buttons))
        with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            win.btn_bib.click()
        self.assertIn("Demo source", target.read_text(encoding="utf8"))
        self.assertEqual((run / "09_bibliography.bib").read_bytes(), b"changed")
        target.unlink()
        (run / P.FORMAT_RECEIPT).unlink()
        win.btn_labs_open_run.click()
        self.assertTrue(win.chk_regenerate_formats.isHidden())
        self.assertFalse(win.chk_regenerate_formats.isChecked())
        self.assertTrue(all(b.isEnabled() and "locally" in b.toolTip() for b in buttons))
        with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            win.btn_bib.click()
        self.assertIn("Demo source", target.read_text(encoding="utf8"))
        self.assertEqual((run / "09_bibliography.bib").read_bytes(), b"changed")

    def test_final_gate_pins_original_preview_and_export(self):
        run = self.saved_run("run-final-version", {"schema": 1, "status": "needs_review"})
        original = (run / "08_report.md").read_text(encoding="utf8")
        (run / "08_report_polished.md").write_text("# Another revision\n", encoding="utf8")
        win = self.window()
        win._on_gate({"stage": "quality", "run_dir": str(run), "title": "Final review"})
        self.assertFalse(win.cbo_report_version.isEnabled())
        win.cbo_report_version.setCurrentIndex(win.cbo_report_version.findData("revised"))
        self.assertEqual(win.cbo_report_version.currentData(), "original")
        self.assertEqual(win._crew_report, original)
        self.assertIn("original shown here", win.lbl_report_version.text())

    def test_markdown_export_rechecks_readiness_and_keeps_original_text(self):
        run = self.saved_run("run-review-md", {"schema": 1, "status": "needs_review"})
        win = self.window()
        win._crew_run_dir = str(run)
        report = "## A draft\n\nThe measurement remains uncertain.\n"
        win._crew_report = report
        target = self.base / "saved.md"
        for bound, draft in ((report, False), (report + "changed", True)):
            (run / "readiness.json").write_text(json.dumps({
                "schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION, "state": "reviewed_draft",
                "report_sha256": PROTOCOL.digest(bound), "publication_ready": False}), encoding="utf-8")
            with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(target), "")) as save:
                win._export_crew_report()
            self.assertEqual(save.call_args.args[2].endswith("-draft.md"), draft)
            self.assertEqual("draft" in win.btn_crew_markdown.text(), draft)
            self.assertEqual(target.read_text("utf-8"), report)

    def test_pdf_export_rechecks_after_render_and_keeps_local_save_behavior(self):
        run = self.saved_run("run-20261029-160000", {"schema": 1, "status": "needs_review"})
        win = self.window()
        win._refresh_labs_runs()
        win._open_labs_run()
        report_file = run / "08_report.md"
        exact = report_file.read_text(encoding="utf-8")
        ready = run / "readiness.json"
        reviewed = {"schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION,
                    "state": "reviewed_draft", "report_sha256": PROTOCOL.digest(exact),
                    "publication_ready": False}
        ready.write_text(json.dumps(reviewed), encoding="utf-8")
        win._render_crew_report()
        self.assertEqual(win.btn_crew_pdf.text(), "Export PDF")

        # The displayed/held content changed since the caption was rendered.
        # Export must recheck the exact, untrimmed content before asking to save.
        current = exact + "\n"
        win._crew_report = current
        picked = self.base / "my-copy"
        before = ready.read_bytes(), report_file.read_bytes()
        with patch.object(ui_main.QFileDialog, "getSaveFileName", return_value=(str(picked), "")) as dialog, \
                patch.object(ui_main, "report_to_pdf") as render, \
                patch.object(ui_main.QDesktopServices, "openUrl"):
            win.btn_crew_pdf.click()
        self.assertEqual(dialog.call_args.args[1], "Export draft PDF")
        self.assertEqual(win.btn_crew_pdf.text(), "Export draft PDF")
        self.assertIn("different report version", win.btn_crew_pdf.toolTip())
        render.assert_called_once_with(current, str(picked.with_suffix(".pdf")))
        self.assertEqual(before, (ready.read_bytes(), report_file.read_bytes()))
        self.assertIn("Draft PDF exported", win.statusBar().currentMessage())

    def test_unverified_resume_is_blocked_even_before_opening_the_report(self):
        run = self.saved_run("run-read-only", {
            "schema": 1, "status": "paused", "workspace_id": "",
            "options": {"task_kind": "survey", "question": "Compare two research methods."}})
        win = self.window()
        for identity, reason in [("", "no workspace_id"), ("ws-other", "another workspace")]:
            marker = {"schema": 1, "status": "paused", "workspace_id": identity,
                      "workflow_version": PROTOCOL.WORKFLOW_VERSION,
                      "production_budget": {"requests": 1, "max_requests": 1}}
            path = run / "context/resume.json"
            path.write_text(json.dumps(marker), encoding="utf-8")
            win._refresh_labs_runs()
            self.assertIn("Run request limit reached", win.lbl_labs_run.text())
            del marker["production_budget"]
            path.write_text(json.dumps(marker), encoding="utf-8")
            win._on_crew_start(resume_from=str(run))
            self.assertFalse(win.btn_labs_resume.isEnabled())
            self.assertIn(reason, win.lbl_labs_run.text())
            self.assertTrue(win.btn_labs_open_run.isEnabled())
            self.assertFalse(FakeCrewWorker.instances)

    def test_run_request_limit_rechecked_on_click_and_saved_report_still_opens(self):
        from core.run_budget import RunBudget
        budget = RunBudget(max_requests=13)
        for i in range(11):
            budget.reserve(str(i), 4, 4)
        run = self.saved_run("run-20261029-140000", {
            "schema": 1, "status": "needs_review", "production_budget": budget.snapshot(),
            "options": {"task_kind": "survey", "question": "Compare two research methods."}})
        # This small marker has no production cap. Its session
        # allowance and calls alone must never be treated as a run cap.
        (run / "context" / "resume.json").write_text(json.dumps({
            "schema": 1, "status": "needs_review", "workflow_version": PROTOCOL.WORKFLOW_VERSION,
            "question": "Compare two research methods.", "task_kind": "survey",
            "workspace_id": ui_main.RS.workspace_identity(run.parent.parent),
            "calls": 11, "max_requests": 11}), encoding="utf-8")
        usage = run / "context" / "usage_checkpoint.json"
        usage.write_text(json.dumps({"production_budget": budget.snapshot()}), encoding="utf-8")
        win = self.window()
        win._refresh_labs_runs()
        self.assertTrue(win.btn_labs_resume.isEnabled())
        win.labs_setup.requests.setValue(400)
        for i in range(11, 13):
            budget.reserve(str(i), 4, 4)
        usage.write_text(json.dumps({"production_budget": budget.snapshot()}), encoding="utf-8")
        before = {p: p.read_bytes() for p in run.rglob("*") if p.is_file()}
        win.btn_labs_resume.click()
        win._on_crew_start(resume_from=str(run))
        self.assertEqual(FakeCrewWorker.instances, [])
        self.assertFalse(win.btn_labs_resume.isEnabled())
        self.assertTrue(win.btn_labs_open_run.isEnabled())
        self.assertIn("Run request limit reached", win.lbl_labs_run.text())
        self.assertIn("start a new run", win.btn_labs_resume.toolTip())
        win.btn_labs_open_run.click()
        self.assertIn("Existing evidence only", win._crew_report)
        self.assertEqual(before, {p: p.read_bytes() for p in run.rglob("*") if p.is_file()})

    def test_resume_limits_retain_pending_human_only_quality_gate(self):
        from core.run_budget import RunBudget
        budget = RunBudget(max_requests=1)
        budget.reserve("one", 1, 1)
        run = self.saved_run("run-20261029-140000", {
            "schema": 1, "status": "paused", "production_budget": budget.snapshot()})
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        marker = {"schema": 1, "workflow_version": PROTOCOL.WORKFLOW_VERSION,
                  "workspace_id": ui_main.RS.workspace_identity(run.parent.parent),
                  "status": "awaiting_approval", "gates_required": True,
                  "production_budget": {"requests": 1, "max_requests": 1}}
        for phase, gate, enabled in (("layers", "literature", False), ("final_gate", "quality", True)):
            marker["progress"] = {"phase": phase, "pending_gates": [gate]}
            (run / "context" / "resume.json").write_text(json.dumps(marker), encoding="utf-8")
            self.assertEqual(ui_main.MainWindow._labs_checkpoint_resumable(run), enabled)

    def test_local_review_finishes_and_releases_real_worker(self):
        import gc
        import weakref
        from core import crew_graph as graph, crew_state, workers
        from core.crew import Crew

        def writer(crew, ctx):
            crew.report = "# Comparison\n\nSynthetic draft for local review.\n"
            crew._write("08_report.md", crew.report)
            return {"verdict": "Accept"}

        base = workspace.ensure_layout()
        crew = Crew("Compare two retrieval methods", "offline", workspace_base=base,
                    task_kind="survey", allow_run=False, run_experiments=False,
                    out_dir=base / "runs" / "run-final-review", semi_autonomous=True)
        nodes = [graph.Node("writer", "writer", "Writer", [], writer)]
        self.enterContext(patch.object(graph, "nodes_for_kind", return_value=nodes))
        self.assertEqual(crew.run(max_revise=0)["status"], "awaiting_approval")
        win = self.window()
        win._refresh_labs_runs()
        self.assertEqual(win.btn_labs_resume.text(), "Review draft")
        with patch.object(ui_main, "CrewWorker", workers.CrewWorker), \
                patch.object(workers.CrewWorker, "GATE_TIMEOUT_S", 10), \
                patch.object(storage, "get_api_key", side_effect=AssertionError("Local review")), \
                patch.object(graph, "_execute_node", side_effect=AssertionError("No new node")), \
                patch.object(ui_main.budget.BUDGET, "remaining", return_value=0):
            self.assertTrue(win.btn_labs_resume.isEnabled(), win.btn_labs_resume.toolTip())
            win.btn_labs_resume.click()
            worker = win._crew_worker
            self.assertIsNotNone(worker, win.labs_setup.error.text() or win.statusBar().currentMessage())
            try:
                deadline = time.monotonic() + 15
                approved = False
                while win._crew_worker is not None and time.monotonic() < deadline:
                    APP.processEvents()
                    if not approved and win.gate_panel.isVisible() and win.btn_gate_ok.isEnabled():
                        self.assertEqual(win._labs_pending_gate, "quality")
                        win.btn_gate_ok.click()
                        approved = True
                    time.sleep(.01)
                self.assertTrue(approved, win.crew_timeline.text() + win.lbl_crew_run_status.text())
                self.assertIsNone(win._crew_worker)
            finally:
                if worker.isRunning():
                    win._on_crew_stop()
                    worker.wait(15000)
            self.assertNotIn(worker, win._workers)
            ref = weakref.ref(worker)
            del worker
            gc.collect()
            self.assertIsNone(ref())
        record = crew_state.read_json(crew.dir, "run.json")
        self.assertEqual(record["execution_status"], "complete")
        self.assertEqual(record["requests_this_session"], 0)
        self.assertFalse(record["readiness"]["publication_ready"])

    def test_review_draft_button_requires_no_key_or_quota_and_can_defer(self):
        self.saved_run("run-local-review", {
            "schema": 1, "status": "awaiting_approval", "gates_required": True,
            "options": {"question": "Review the saved report", "task_kind": "survey"},
            "production_budget": {"requests": 1, "max_requests": 1},
            "progress": {"phase": "final_gate", "pending_gates": ["quality"]}})
        win = self.window()
        win._refresh_labs_runs()
        self.assertEqual(win.btn_labs_resume.text(), "Review draft")
        with patch.object(storage, "get_api_key", side_effect=AssertionError("Local review")), \
                patch.object(ui_main.budget.BUDGET, "remaining", return_value=0):
            win.btn_labs_resume.click()
        worker = FakeCrewWorker.instances[-1]
        self.assertTrue(worker.options["review_only"])
        worker.gate.emit({"stage": "quality", "title": "Final review"})
        self.assertEqual(win.btn_gate_stop.text(), "Reject and stop")
        win.btn_gate_later.click()
        self.assertTrue(win._crew_stop_flag["stop"])
        self.assertFalse(hasattr(worker, "decision"))
        worker.running = False

    def test_early_failure_shows_unknown_usage_without_claiming_a_save(self):
        win = self.window()
        win._on_crew_done({"status": "error", "execution_status": "error", "calls": None,
                           "tokens": None, "dir": None, "error": "Invalid checkpoint"})
        self.assertIn("HTTP unknown", win.crew_timeline.text())
        self.assertIn("tokens unknown", win.statusBar().currentMessage())
        self.assertNotIn("were saved", win.lbl_crew_run_status.text())
        self.assertIn("Invalid checkpoint", win.crew_timeline.text())

    def test_save_failure_is_distinct_from_a_stopped_run(self):
        win = self.window()
        win._on_crew_done({"status": "save_failed", "save_failed": True, "execution_status": "complete",
                           "save_error": "disk full", "calls": 1, "tokens": 0})
        self.assertEqual(win.lbl_crew_run_status.property("state"), "error")
        self.assertIn("could not be saved", win.lbl_crew_run_status.text())
        self.assertIn("disk full", win.crew_timeline.text())
        self.assertIn("tokens unknown", win.crew_timeline.text())
        self.assertFalse(win.save_notice.repair.isVisible())

    def test_history_repair_uses_selected_commit_after_restart_and_no_model(self):
        from core.run_budget import RunBudget
        from core.run_finalize import finalize_run
        from PySide6.QtTest import QTest

        folder = self.base / "workspace" / "runs" / "run-history"
        folder.mkdir(parents=True)
        budget = RunBudget(max_requests=3)
        budget.reserve("settled", 200, 80)
        budget.settle("settled", {"usage_complete": True, "prompt": 83, "total": 40, "reasoning": 5})
        budget.reserve("unknown", 200, 80)
        draft = "# Study\n"
        (folder / "08_report.md").write_bytes(draft.encode())
        with patch.object(storage, "save_crew_run", side_effect=OSError("store unavailable")):
            result = finalize_run(folder, {
                "id": folder.name, "question": "A saved study", "task_kind": "survey",
                "execution_status": "complete", "status": "needs_review",
                "has_report": True, "report_sha256": PROTOCOL.digest(draft),
                "calls": 12, "tokens": 0, "production_usage": budget.snapshot()})
        original = (folder / "run.json").read_bytes()
        win = self.window()
        win._on_crew_done(result)
        self.assertIn("Run complete. Draft needs review", win.lbl_crew_run_status.text())
        self.assertIn("1 confirmed HTTP", win.crew_timeline.text())
        self.assertIn("tokens unknown", win.crew_timeline.text())
        self.assertTrue(win.save_notice.repair.isVisible())
        self.assertIn("history", win.save_notice.message.text().lower())
        win.close()

        reopened = self.window()
        reopened._refresh_labs_runs()
        reopened.btn_labs_open_run.click()
        self.assertEqual(reopened._crew_report, draft)
        self.assertIn("1 confirmed HTTP", reopened.crew_timeline.text())
        self.assertTrue(reopened.save_notice.repair.isVisible())
        with patch.object(storage, "get_api_key", side_effect=AssertionError("No key required")):
            reopened.save_notice.repair.click()
            for _ in range(150):
                QTest.qWait(10)
                if not reopened.save_notice.repair.isVisible():
                    break
        self.assertFalse(reopened.save_notice.repair.isVisible())
        self.assertEqual(storage.get_crew_run(folder.name)["commit_id"], result["commit_id"])
        self.assertEqual((folder / "run.json").read_bytes(), original)
        self.assertEqual(FakeCrewWorker.instances, [])

    def test_run_success_does_not_label_unvalidated_content_as_complete(self):
        win = self.window()
        win._on_crew_done({"status": "needs_review", "execution_status": "complete",
                           "validation_passed": False})
        self.assertIn("Run complete. Draft needs review", win.lbl_crew_run_status.text())
        self.assertEqual(win.lbl_crew_run_status.property("state"), "warning")
        win._on_crew_done({"status": "needs_review", "execution_status": "error",
                           "production_usage": {"requests": 13, "max_requests": 13}})
        self.assertIn("Run request limit reached", win.lbl_crew_run_status.text())
        win._on_crew_done({"status": "awaiting_approval", "pending_gates": ["literature"],
                           "production_usage": {"requests": 13, "max_requests": 13}})
        self.assertIn("Run request limit reached", win.lbl_crew_run_status.text())
        self.assertNotIn("Resume", win.crew_timeline.text())

    def test_history_resume_schema_current_permission_and_caps(self):
        resumable = self.saved_run("run-20261029-120000", {
            "schema": 1, "status": "paused",
            "options": {"question": "Saved literature survey question.", "task_kind": "survey"}})
        completed = self.saved_run("run-20261028-120000", {"schema": 1, "status": "complete"})
        old = self.saved_run("run-20261027-120000", {"status": "paused"})
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertEqual(win.cbo_labs_runs.count(), 3)
        for path, enabled in ((completed, False), (old, False), (resumable, True)):
            win.cbo_labs_runs.setCurrentIndex(win.cbo_labs_runs.findData(str(path)))
            self.assertEqual(win.btn_labs_resume.isEnabled(), enabled)
        # Setup can be blank/different: the worker reconstructs saved question and inputs.
        win.txt_question.setPlainText("An unrelated new experiment question.")
        win.labs_setup.requests.setValue(150)
        win.btn_labs_resume.click()
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["resume_from"], str(resumable))
        self.assertEqual(worker.question, "Saved literature survey question.")
        self.assertEqual(win._crew_question, worker.question)
        self.assertEqual(win._crew_kind, "survey")
        self.assertEqual(worker.options["task_kind"], "survey")
        self.assertEqual(win.txt_question.toPlainText(), "An unrelated new experiment question.")
        self.assertFalse(worker.options["allow_run"])
        self.assertTrue(worker.options["preserve_resume_settings"])
        self.assertIsNone(worker.options["workspace_base"])
        self.assertFalse(win.btn_labs_resume.isEnabled())
        self.assertTrue(win.btn_crew_stop.isEnabled())

    def test_workspace_change_refreshes_run_history_immediately(self):
        old = self.saved_run("run-20261029-120000", {"schema": 1, "status": "paused"})
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        self.assertEqual(win.cbo_labs_runs.currentData(), str(old))
        new_base = self.base / "new-workspace"
        new_run = new_base / "runs" / "run-20261030-120000"
        (new_run / "context").mkdir(parents=True)
        (new_run / "context" / "resume.json").write_text(
            json.dumps({"schema": 1, "status": "complete"}), encoding="utf-8")
        workspace.set_root(new_base)
        win._workspace_changed()
        self.assertEqual(win.labs_tools.currentIndex(), 1)
        self.assertEqual(win.cbo_labs_runs.count(), 1)
        self.assertEqual(win.cbo_labs_runs.currentData(), str(new_run))
        self.assertEqual(win.cbo_labs_runs.findData(str(old)), -1)
        self.assertFalse(win.btn_labs_resume.isEnabled())

    def test_large_checkpoint_prefers_small_resume_metadata_and_saved_task(self):
        run = self.saved_run("run-20261029-140000", {
            "schema": 1, "status": "paused", "context": "x" * (3 * 1024 * 1024),
            "options": {"question": "Older checkpoint question.", "task_kind": "paper"}})
        metadata_path = run / "context" / "resume.json"
        metadata_path.write_text(json.dumps({
            "schema": 1, "status": "paused", "workflow_version": PROTOCOL.WORKFLOW_VERSION,
            "question": "Saved long-run survey question.", "task_kind": "survey",
            "workspace_id": ui_main.RS.workspace_identity(run.parent.parent),
            "progress": {"phase": "layers", "next_layer": 2}, "calls": 123}), encoding="utf-8")
        self.assertGreater((run / "context" / "checkpoint.json").stat().st_size, 2 * 1024 * 1024)
        real_open = Path.open

        def metadata_only(path, *args, **kwargs):
            if path == run / "context" / "checkpoint.json":
                raise AssertionError("Small resume metadata must avoid reading the large checkpoint")
            return real_open(path, *args, **kwargs)

        with patch.object(Path, "open", metadata_only):
            win = self.window()
            win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
            self.assertTrue(win.btn_labs_resume.isEnabled())
            win.txt_question.setPlainText("Different question for a future run.")
            win.labs_setup.radios["paper_from_existing_results"].setChecked(True)
            win.btn_labs_resume.click()
            self.assertEqual(win._crew_question, "Saved long-run survey question.")
            self.assertEqual(win._crew_kind, "survey")
            self.assertEqual(FakeCrewWorker.instances[-1].question, win._crew_question)
            self.assertFalse(FakeCrewWorker.instances[-1].options["allow_run"])
        # A complete metadata record must not fall back to a stale paused checkpoint.
        metadata_path.write_text(json.dumps({"schema": 1, "status": "complete"}), encoding="utf-8")
        self.assertFalse(win._labs_checkpoint_resumable(run))

    def test_checkpoint_fallback_and_metadata_size_caps(self):
        run = self.saved_run("run-20261029-150000", {
            "schema": 1, "status": "paused", "context": "x" * (3 * 1024 * 1024),
            "options": {"question": "Fallback saved question.", "task_kind": "forecast"}})
        self.assertTrue(ui_main.MainWindow._labs_checkpoint_resumable(run))
        metadata_path = run / "context" / "resume.json"
        # Oversized metadata is not parsed; the bounded checkpoint is still usable.
        metadata_path.write_text(json.dumps({
            "schema": 1, "status": "complete", "padding": "x" * (64 * 1024)}), encoding="utf-8")
        self.assertTrue(ui_main.MainWindow._labs_checkpoint_resumable(run))
        record = ui_main.MainWindow._labs_resume_metadata(run)
        self.assertEqual(record["options"]["question"], "Fallback saved question.")
        checkpoint_path = run / "context" / "checkpoint.json"
        # Sparse oversized fixture verifies the cap without constructing a giant JSON value.
        with checkpoint_path.open("wb") as source:
            source.truncate(32 * 1024 * 1024 + 1)
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))
        metadata_path.unlink()
        checkpoint_path.write_text(json.dumps({"status": "paused"}), encoding="utf-8")
        self.assertFalse(ui_main.MainWindow._labs_checkpoint_resumable(run))

    def test_draft_reader_keeps_code_literal_and_selects_across_paragraphs(self):
        from PySide6.QtCore import QUrl
        from core.labs_ui import DraftReader
        reader = DraftReader()
        self.addCleanup(reader.deleteLater)
        code = 'if x < y:\n    print("<b>text</b> & **literal**")'
        reader.show_draft("# Heading\n\n**First** paragraph\n\n- Second\n\n> Quote\n\n"
                          f"```python\n{code}\n```\n\nLast paragraph")
        self.assertTrue(reader.isReadOnly())
        self.assertFalse(reader.openLinks())
        self.assertIn(code, reader.toPlainText())
        reader.selectAll()
        selection = reader.textCursor().selectedText()
        for part in ("Heading", "First paragraph", "•", "Second", "Quote", "Last paragraph"):
            self.assertIn(part, selection)
        with patch.object(ui_main.QDesktopServices, "openUrl") as opened:
            reader.anchorClicked.emit(QUrl("file:///private"))
            self.assertFalse(opened.called)
            url = QUrl("https://example.org/paper")
            reader.anchorClicked.emit(url)
            opened.assert_called_once_with(url)
        reader.show_draft("Replacement")
        self.assertEqual(reader.toPlainText(), "Replacement")

    def test_report_reading_and_lazy_artifacts(self):
        run = self.saved_run("run-20261029-130000", None)
        report = "# A long report\n\n" + ("Readable evidence and limitations. " * 30 + "\n\n") * 60
        (run / "08_report.md").write_text(report, encoding="utf-8")
        win = self.window()
        win.labs_tools.setCurrentIndex(next(i for i in range(win.labs_tools.count()) if win.labs_tools.tabText(i) == 'Runs'))
        win.btn_labs_open_run.click()
        self.assertEqual(win._crew_kind, "survey")
        self.assertEqual(win._crew_report, report)
        self.assertEqual(win.crew_tabs.currentIndex(), 1)
        APP.processEvents()
        self.assertGreater(win.crew_rep_scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(win.crew_rep_scroll.horizontalScrollBar().maximum(), 0)
        reader = win.crew_rep_scroll
        frame = reader.document().rootFrame().frameFormat()
        self.assertLessEqual(reader.viewport().width() - frame.leftMargin() - frame.rightMargin(), 1080)
        self.assertEqual(reader.toPlainText().count("Readable evidence and limitations."), 1800)
        self.assertGreater(win.crew_artifacts_layout.count(), 0)
        toggle = win.crew_artifacts_layout.itemAt(0).widget()
        wrapper = win.crew_artifacts_layout.itemAt(1).widget()
        self.assertIsInstance(toggle, QPushButton)
        self.assertFalse(toggle.isChecked())
        self.assertFalse(wrapper.findChildren(QLabel, "msgtext"))
        toggle.click()
        deadline = time.monotonic() + 5
        while not wrapper.findChildren(QLabel, "msgtext") and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(0.01)
        self.assertTrue(wrapper.findChildren(QLabel, "msgtext"))
        count = len(wrapper.findChildren(QLabel))
        toggle.click()
        toggle.click()
        self.assertEqual(len(wrapper.findChildren(QLabel)), count)

    def test_run_spec_contract_for_two_drafts_and_real_materials(self):
        from core import run_spec as RS
        from core.workers import CrewWorker as RealCrewWorker
        win = self.window()
        base = self.fill_topic(win)  # draft A
        spec_a = win._build_run_preview()
        self.assertEqual(spec_a.question, "How does heat affect city blocks?")
        self.assertEqual(spec_a.task_kind, "survey")
        self.assertEqual(spec_a.search_mode, "web")
        self.assertEqual(spec_a.limits.requests, 43)
        self.assertEqual(spec_a.input_rels, ["notes.md"])
        self.assertEqual(spec_a.gates, RS.APPROVAL_GATES)
        self.assertFalse(spec_a.run_experiments)
        self.assertNotIn("api_key", spec_a.to_dict())
        self.assertIsNone(spec_a.research_mode)

        # Draft B: different question, inputs, chat context and request cap.
        (base / "second.md").write_text("Only for draft B", encoding="utf-8")
        win.txt_question.setPlainText("What changes for the second study?")
        win.labs_setup.requests.setValue(57)
        win.workspace_panel.inputs = ["second.md"]
        win.workspace_panel._inputs_changed()
        win._crew_pending_ctx = "Private second draft history"
        win._crew_pending_seeds = [{"title": "Second source"}]
        spec_b = win._build_run_preview()
        self.assertNotEqual(spec_a.digest(), spec_b.digest())
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        spec = worker.options["run_spec"]
        self.assertEqual(spec.digest(), spec_b.digest())
        self.assertEqual(worker.question, spec_b.question)
        self.assertEqual(worker.options["max_requests"], 57)
        self.assertEqual(worker.options["chat_context"], "Private second draft history")
        self.assertEqual(worker.options["seed_papers"], [{"title": "Second source"}])
        self.assertEqual(worker.options["workspace_files"], ["second.md"])
        self.assertEqual(worker.options["task_kind"], "survey")
        self.assertIsNone(worker.options["research_mode"])
        RealCrewWorker._validate_run_spec(
            spec, question=worker.question, task_kind=worker.options["task_kind"],
            max_requests=worker.options["max_requests"],
            article_words=worker.options["article_words"],
            gates_enabled=worker.options["gates_enabled"],
            run_experiments=worker.options["run_experiments"],
            allow_run=worker.options["allow_run"],
            chat_context=worker.options["chat_context"],
            seed_papers=worker.options["seed_papers"],
            workspace_files=worker.options["workspace_files"],
            resume_from=worker.options["resume_from"],
            research_mode=worker.options["research_mode"],
            project_file=worker.options["project_file"])
        with self.assertRaises(RS.RunSpecChanged):
            RealCrewWorker._validate_run_spec(
                spec, question="A different question", task_kind="survey",
                max_requests=57, article_words=spec.limits.words, gates_enabled=True,
                run_experiments=False, allow_run=False, chat_context="",
                seed_papers=[], workspace_files=["second.md"], resume_from=None,
                research_mode=None, project_file=None)
        worker.running = False
        worker.done.emit({"status": "error", "question": worker.question})
        worker.finished.emit()

        # Return to A, then switch B to a real Materials project.
        win.txt_question.setPlainText("How does heat affect city blocks?")
        win.labs_setup.requests.setValue(43)
        win.workspace_panel.inputs = ["notes.md"]
        win.workspace_panel._inputs_changed()
        win._crew_pending_ctx = "Private topic history"
        win._crew_pending_seeds = [{"title": "Urban heat"}]
        win.lbl_crew_ctx.setText("Saved topic context")
        win.crew_ctx_row.show()
        self.assert_topic(win)
        self.assertEqual(win._build_run_preview().digest(), spec_a.digest())
        project = self.load_results(win, approve=True)
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        spec = worker.options["run_spec"]
        self.assertEqual(spec.question, project["question"])
        self.assertEqual(spec.task_kind, "paper")
        self.assertEqual(spec.search_mode, "none")
        self.assertEqual(spec.project_file, worker.options["project_file"])
        self.assertEqual(spec.research_mode, "paper_from_existing_results")
        self.assertEqual(len(spec.project_version), 64)
        self.assertEqual(worker.options["chat_context"], "")
        self.assertEqual(worker.options["workspace_files"], [])
        self.assertTrue(all(item.source == "material" for item in spec.inputs))
        worker.running = False
        worker.done.emit({"status": "ok", "question": worker.question})
        worker.finished.emit()

        # A workspace switch cannot silently reuse the old contract.
        other = self.base / "other-workspace"
        other.mkdir()
        workspace.set_root(other)
        win._workspace_changed()
        with self.assertRaises(RS.RunSpecError):
            win._build_run_preview()

    def test_run_spec_preview_blocks_inputs_changed_after_preview_and_uses_checkpoint_on_resume(self):
        from core import run_spec as RS
        win = self.window()
        base = self.fill_topic(win)
        spec = win._build_run_preview()
        (base / "notes.md").write_text("Edited after preview", encoding="utf-8")
        self.assertFalse(win._verify_run_preview(spec))
        self.assertIn("changed after preview", win.labs_setup.error.text().lower())
        self.assertFalse(FakeCrewWorker.instances)
        win._on_crew_start()
        self.assertEqual(FakeCrewWorker.instances[-1].options["run_spec"].inputs[0].sha256,
                         win._build_run_preview().inputs[0].sha256)
        FakeCrewWorker.instances[-1].running = False

        # Resume takes its question and gates from the checkpoint, not Setup's draft A.
        run = self.saved_run("run-resume", {
            "schema": 1, "status": "awaiting_approval", "semi_autonomous": True,
            "gates_required": True,
            "options": {"question": "Continue the saved research question.", "task_kind": "survey"}})
        win._on_crew_start(resume_from=str(run))
        worker = FakeCrewWorker.instances[-1]
        spec = worker.options["run_spec"]
        self.assertEqual(spec.question, "Continue the saved research question.")
        self.assertEqual(spec.resume_from, str(run))
        self.assertEqual(spec.workspace_id, RS.workspace_identity(workspace.active_base()))
        self.assertEqual(worker.options["expected_workspace_id"], spec.workspace_id)
        self.assertEqual(spec.gates, RS.APPROVAL_GATES)
        self.assertEqual(spec.inputs, ())
        self.assertEqual(spec.chat_context, "")
        self.assertEqual(spec.question, worker.question)
        self.assertNotEqual(spec.question, "How does heat affect city blocks?")
        self.assertTrue(win._verify_run_preview(spec, resume_from=str(run)))


    def test_selective_rerun_preview_cancel_changed_input_and_confirm(self):
        from core import crew_graph as graph, crew_protocol as protocol, crew_state as state
        from core.crew import Crew
        from core.run_budget import RunBudget
        win = self.window()
        base = workspace.ensure_layout()
        run = base / "runs" / "run-survey-saved"
        old = Crew("A saved literature survey", "offline", workspace_base=base, out_dir=run,
                   task_kind="survey", long_run=True, autonomous_web=True, run_experiments=False,
                   max_requests=10, production_budget=RunBudget(50_000, 10))
        old.report = "# Results\n\nA preliminary observation."
        old._write("08_report.md", old.report)
        nodes = graph.nodes_for_kind("survey", allow_code=False, autonomous=True)
        receipts = {node.name: {"state": "complete", "workflow_version": protocol.WORKFLOW_VERSION,
                               "output": {}, "output_sha256": protocol.digest({})} for node in nodes}
        state.checkpoint(old, {"node_receipts": receipts, "report": old.report, "validation_passed": True},
                         graph_signature=protocol.digest([(n.name, n.deps) for n in nodes]),
                         completed_nodes=sorted(receipts), phase="complete")
        panel = win.labs_studio_panel
        win._open_labs_destination("runs")
        self.assertEqual(win.cbo_labs_runs.currentData(), str(run))
        with patch.object(storage, "get_api_key", side_effect=AssertionError("Preview opened key")), \
             patch.object(win, "_approve_rerun", return_value=False) as approve:
            win.btn_labs_rerun.click()
            self.assertEqual(panel.tabs.currentIndex(), 2)
            self.assertEqual(panel.r_run_combo.currentData(), str(run))
            approve.assert_not_called()
            self.assertTrue(panel.btn_r_start.isEnabled(), panel.r_preview_out.toPlainText())
            self.assertIn("10 requests left", panel.r_preview_out.toPlainText())
            self.assertIn("OpenRouter", panel.r_preview_out.toPlainText())
            panel.btn_r_start.click()
            self.assertEqual(approve.call_count, 1)
            self.assertIn("Cancelled", panel.r_status.text())
            self.assertFalse(panel.btn_r_start.isEnabled())
            panel.btn_r_preview.click()
            panel.r_change_kind.setCurrentIndex(panel.r_change_kind.findData("rewrite"))
            self.assertFalse(panel.btn_r_start.isEnabled())
            panel.r_change_kind.setCurrentIndex(panel.r_change_kind.findData("review_only"))
            panel.btn_r_preview.click()
            old._write("08_report.md", "Locally changed")
            panel.btn_r_start.click()
            self.assertIn("Preview again", panel.r_status.text())
            self.assertEqual(approve.call_count, 1)
        self.assertEqual(FakeCrewWorker.instances, [])
        old._write("08_report.md", old.report)
        panel.btn_r_preview.click()
        with patch.object(win, "_approve_rerun", return_value=True):
            panel.btn_r_start.click()
        self.assertEqual(len(FakeCrewWorker.instances), 1, panel.r_status.text())
        worker = FakeCrewWorker.instances[-1]
        plan = worker.options["retry_plan"]
        self.assertEqual(plan.node, "reviewer")
        self.assertEqual(plan.run_dir, run)
        self.assertEqual(worker.question, old.question)
        self.assertEqual(worker.options["expected_workspace_id"], plan.workspace_id)
        self.assertFalse(worker.options["allow_run"])
        worker.running = False

    def test_topic_preview_includes_context_and_rechecks_files_after_confirmation(self):
        from core import send_preview
        win = self.window()
        base = self.fill_topic(win)
        with patch.object(win, "_confirm_send_preview", return_value=False) as confirm:
            win.btn_crew_run.click()
        self.assertFalse(FakeCrewWorker.instances)
        summary = confirm.call_args.args[0]
        self.assertTrue(summary["external_search"])
        self.assertEqual(summary["call_cap"], 43)
        self.assertEqual(summary["selected_files"][0]["id"], "notes.md")
        displayed = send_preview.describe_preview(summary)
        self.assertIn("selected sources (1)", displayed)
        self.assertIn("chat (", displayed)
        self.assertNotIn("Only for the topic", displayed)
        self.assertNotIn(win._crew_pending_ctx, displayed)

        def edit_while_confirming(_summary):
            (base / "notes.md").write_text("Changed after preview", encoding="utf8")
            return True
        win._confirm_send_preview = edit_while_confirming
        win.btn_crew_run.click()
        self.assertFalse(FakeCrewWorker.instances)
        self.assertIn("inputs", win.labs_setup.error.text())

    def test_linked_survey_preview_matches_worker_search(self):
        win = self.window()
        base = workspace.ensure_layout()
        project = dict(schema=1, project_id="survey", mode="literature_synthesis",
                       question="Review the selected literature.", materials=[])
        (base / "survey.json").write_text(json.dumps(project), encoding="utf8")
        panel = win.workspace_panel.research_panel
        panel.load_project("survey.json")
        panel.validate_inputs()
        panel.reviewer.setText("Researcher")
        panel.artifacts.topLevelItem(0).setSelected(True)
        panel.derivations.setChecked(True)
        panel.grant_selected()
        with patch.object(win, "_confirm_send_preview", return_value=True) as confirm:
            win.btn_crew_run.click()
        worker = FakeCrewWorker.instances[-1]
        worker.running = False
        self.assertTrue(confirm.call_args.args[0]["external_search"])
        self.assertTrue(worker.options["autonomous_web"])

    def test_project_preview_error_blocks_worker(self):
        from core import send_preview
        win = self.window()
        self.load_results(win, approve=True)
        with patch.object(send_preview, "build_send_preview", side_effect=OSError("Cannot read selection")):
            win.btn_crew_run.click()
        self.assertFalse(FakeCrewWorker.instances)
        self.assertIn("Cannot read selection", win.labs_setup.error.text())

    def test_start_writing_explains_missing_derived_permission_before_start(self):
        win = self.window()
        self.load_results(win, approve=True, derivations=False)
        panel = win.workspace_panel.research_panel
        win.btn_crew_run.click()
        self.assertFalse(FakeCrewWorker.instances)
        self.assertFalse(panel.derivations.isChecked())
        self.assertEqual(panel.steps.currentIndex(), 3)
        self.assertIn("derived context", win.labs_setup.error.text())

    def test_pre_send_confirmation_blocks_start_and_pins_payload_digest(self):
        from core import research_sharing as S, sharing_store as SS
        win = self.window()
        self.fill_topic(win)
        self.load_results(win, approve=True)
        panel = win.workspace_panel.research_panel
        base = workspace.ensure_layout()
        recipient = panel.recipient.text()
        SS.update_store(base, lambda s: S.grant(
            s, S.artifact("project", panel.project["project_id"], panel.project),
            "provider", recipient, reviewer="Researcher",
            granted_at="2026-11-21T00:00:00Z"))
        preview = win._build_run_preview()
        self.assertTrue(preview.payload_sha256)

        seen = []
        refuse = lambda summary, **kw: (seen.append(summary), False)[1]
        win._confirm_send_preview = refuse
        panel.confirm_send_preview = refuse
        before = len(FakeCrewWorker.instances)
        win._on_crew_start()
        self.assertEqual(len(FakeCrewWorker.instances), before)
        self.assertTrue(seen)
        summary = seen[-1]
        self.assertEqual(summary["recipient"], recipient)
        self.assertEqual(summary["payload_sha256"], preview.payload_sha256)
        self.assertNotIn("Compare the supplied latency results", str(summary))
        self.assertNotIn("PRIVATE_CANARY", str(summary))

        win._confirm_send_preview = lambda summary, **kw: True
        win._on_crew_start()
        worker = FakeCrewWorker.instances[-1]
        self.assertEqual(worker.options["run_spec"].payload_sha256, preview.payload_sha256)
        worker.running = False
        worker.done.emit({"status": "ok", "question": worker.question})
        worker.finished.emit()


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        _network_guard.stop()
        _secret_guard.stop()
        _TEMP.cleanup()
